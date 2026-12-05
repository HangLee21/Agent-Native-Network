"""Bounded independent cache-only receipt observation; never sends packets."""
import collections
import json
import sqlite3
import threading
import time
import uuid

class Collector:
    def __init__(self,path,factory,payload,emit,*,budget=45,interval=3,max_jobs=128):
        self.factory=factory;self.payload=payload;self.emit=emit;self.budget=budget;self.interval=interval;self.max_jobs=max_jobs
        self.lock=threading.Lock();self.wake=threading.Event();self.queues={};self.total=0;self.pending=0;self.closed=False
        self.db_lock=threading.Lock();self.db=sqlite3.connect(path,check_same_thread=False,timeout=3)
        self.db_closed=False
        self.db.execute('CREATE TABLE observations (request_id TEXT PRIMARY KEY, event_json TEXT NOT NULL)');self.db.commit()
    def add(self,event):
        observer=event['dst']
        with self.lock:
            if self.closed or self.total>=self.max_jobs: return False
            self.total+=1;self.pending+=1
            job={'event':dict(event),'expiry':time.monotonic()+self.budget,'due':0}
            queue=self.queues.get(observer)
            if queue is None:
                queue=collections.deque();self.queues[observer]=queue
                threading.Thread(target=self._work,args=(observer,),daemon=True).start()
            queue.append(job)
        self.wake.set();return True
    def finish(self):
        with self.lock:self.closed=True
        self._close_if_done()
        self.wake.set()
    def _close_if_done(self):
        with self.lock: ready=self.closed and self.pending==0
        if ready:
            with self.db_lock:
                if not self.db_closed:self.db.close();self.db_closed=True
    def status(self):
        with self.lock:return {'state':'complete' if self.closed and not self.pending else 'collecting','pending':self.pending}
    def _work(self,observer):
        while True:
            with self.lock:
                queue=self.queues[observer]
                if not queue and self.closed: return
                job=queue.popleft() if queue else None
            if job is None:
                self.wake.wait(.1);self.wake.clear();continue
            now=time.monotonic()
            if now<job['due']:
                with self.lock:queue.append(job)
                self.wake.wait(min(.2,job['due']-now));self.wake.clear();continue
            event=job['event']; found=None; reason='not_observed'
            if now<job['expiry']:
                args={'boot_id':event['destination_boot'],'origin':event['origin'],'origin_boot':event['origin_boot'],
                      'seq':event['seq'],'dst':observer,'payload_hex':self.payload}
                try:
                    reply=self.factory().call(observer,'cached_find',args,uuid.uuid4().hex,timeout=min(12,max(.1,job['expiry']-now)))
                    rows=reply.get('records');age=reply.get('age_ms');count=reply.get('match_count');trunc=reply.get('matches_truncated')
                    if (reply.get('ok') is not True or reply.get('cmd')!='cached_find' or reply.get('node_id')!=observer or
                        reply.get('observer')!=observer or reply.get('boot_id')!=args['boot_id'] or reply.get('source')!='reader_cache' or
                        type(reply.get('gap')) is not bool or type(age) is not int or not 0<=age<=30000 or
                        not isinstance(rows,list) or len(rows)>8 or type(count) is not int or count<len(rows) or
                        type(trunc) is not bool or trunc!=(count>len(rows))): raise ValueError('cache_invalid_or_stale')
                    reason='history_or_capture_gap_unknown' if reply['gap'] else 'not_observed'
                    for row in rows:
                        if (not isinstance(row,dict) or type(row.get('cursor')) is not int or not 1<=row['cursor']<=9007199254740991 or
                            type(row.get('origin_boot')) is not int or type(row.get('seq')) is not int or
                            any(row.get(k)!=args[k] for k in ('origin','origin_boot','seq','dst','payload_hex'))): raise ValueError('cache_identity_invalid')
                        if row.get('kind')=='destination_received':
                            found={'kind':'destination_received','request_id':event['request_id'],'flow_id':event['flow_id'],
                                'phase':event['phase'],'origin':event['origin'],'origin_boot':event['origin_boot'],'seq':event['seq'],
                                'dst':observer,'observer':observer,'observer_boot':args['boot_id'],'payload_sha256':event['payload_sha256'],
                                'cursor':row['cursor'],'cache_age_ms':age,'cache_gap':reply['gap'],'evidence_source':'reader_cache',
                                'at_ms':int(time.monotonic()*1000),'observed_at_ms':int(time.time()*1000)}
                            break
                except Exception: reason='cache_unavailable_or_invalid'
            if found:
                try:
                    with self.db_lock:
                        self.db.execute('INSERT OR IGNORE INTO observations VALUES (?,?)',(event['request_id'],json.dumps(found)))
                        self.db.commit()
                    self.emit(found)
                except Exception: found=None;reason='receipt_evidence_unavailable'
            if found or time.monotonic()>=job['expiry']:
                if not found:
                    try:self.emit({'kind':'destination_unknown','request_id':event['request_id'],'flow_id':event['flow_id'],
                                   'phase':event['phase'],'dst':observer,'reason':reason})
                    except Exception:pass
                with self.lock:self.pending-=1
                self._close_if_done()
            else:
                job['due']=time.monotonic()+self.interval
                with self.lock:queue.append(job)
