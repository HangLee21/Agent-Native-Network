"""Bounded per-run observation of real board cache records; no UART or radio writes."""
import collections
import json
import sqlite3
import threading
import time
import uuid
from .tailnet import TailnetError
from .route_readiness import observe_packet_reply

SCHEMA = '''
CREATE TABLE IF NOT EXISTS mobility_user_requests (
    request_id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, run_id TEXT NOT NULL,
    state TEXT NOT NULL, error TEXT, restoration TEXT
);
CREATE TABLE IF NOT EXISTS mobility_run_observers (
    run_id TEXT NOT NULL, observer TEXT NOT NULL, observer_boot INTEGER NOT NULL,
    PRIMARY KEY(run_id,observer)
);
CREATE TABLE IF NOT EXISTS mobility_run_packets (
    run_id TEXT NOT NULL, request_id TEXT NOT NULL, origin TEXT NOT NULL, origin_boot INTEGER NOT NULL,
    seq INTEGER NOT NULL, dst TEXT NOT NULL, payload_hex TEXT NOT NULL, created_at INTEGER NOT NULL,
    PRIMARY KEY(run_id,request_id)
);
CREATE TABLE IF NOT EXISTS mobility_run_packet_context (
    run_id TEXT NOT NULL, request_id TEXT NOT NULL, packet_index INTEGER, phase_index INTEGER, expected_allow TEXT,
    PRIMARY KEY(run_id,request_id)
);
CREATE TABLE IF NOT EXISTS mobility_run_packet_flows (
    run_id TEXT NOT NULL, request_id TEXT NOT NULL, flow_id TEXT NOT NULL,
    PRIMARY KEY(run_id,request_id)
);
CREATE TABLE IF NOT EXISTS mobility_run_attempts (
    run_id TEXT NOT NULL, request_id TEXT NOT NULL, flow_id TEXT NOT NULL,
    packet_index INTEGER NOT NULL, phase_index INTEGER NOT NULL, origin TEXT NOT NULL, dst TEXT NOT NULL,
    started_ms INTEGER, finished_ms INTEGER, outcome TEXT NOT NULL,
    PRIMARY KEY(run_id,request_id)
);
CREATE TABLE IF NOT EXISTS mobility_run_observation_meta (
    run_id TEXT NOT NULL, request_id TEXT NOT NULL, observer TEXT NOT NULL, kind TEXT NOT NULL,
    board_at_ms INTEGER, gap_scope TEXT, oldest_cursor INTEGER, latest_cursor INTEGER,
    PRIMARY KEY(run_id,request_id,observer,kind)
);
CREATE TABLE IF NOT EXISTS mobility_run_gap_checks (
    run_id TEXT NOT NULL, request_id TEXT NOT NULL, observer TEXT NOT NULL,
    checked_at INTEGER NOT NULL, baseline_cursor INTEGER, oldest_cursor INTEGER,
    reader_gap_flag INTEGER, window_relation TEXT, baseline_exact INTEGER,
    PRIMARY KEY(run_id,request_id,observer)
);
CREATE TABLE IF NOT EXISTS mobility_run_observations (
    run_id TEXT NOT NULL, request_id TEXT NOT NULL, observer TEXT NOT NULL, observer_boot INTEGER NOT NULL,
    kind TEXT NOT NULL, cursor INTEGER NOT NULL, observed_at INTEGER NOT NULL, cache_age_ms INTEGER NOT NULL,
    cache_gap INTEGER NOT NULL, PRIMARY KEY(run_id,request_id,observer,kind)
);
CREATE TABLE IF NOT EXISTS mobility_run_route_attempts (
    run_id TEXT NOT NULL, request_id TEXT NOT NULL, observer TEXT NOT NULL,
    observer_boot INTEGER NOT NULL, request INTEGER NOT NULL, board_at_ms INTEGER NOT NULL,
    observed_at INTEGER NOT NULL, coverage TEXT NOT NULL, evidence_json TEXT NOT NULL,
    PRIMARY KEY(run_id,request_id)
);
'''


def init_schema(store):
    with store.lock:
        store.db.executescript(SCHEMA)
        store.db.commit()


def record_attempt(store,run_id,flow,rid,index,phase):
    with store.lock:
        store.db.execute('INSERT INTO mobility_run_attempts VALUES(?,?,?,?,?,?,?,NULL,NULL,?)',
                         (run_id,rid,flow['flow_id'],index,phase,flow['origin'],flow['dst'],'reserved'))
        store.db.commit()


def update_attempt(store,run_id,rid,at_ms,outcome):
    with store.lock:
        if outcome=='dispatching':
            store.db.execute('UPDATE mobility_run_attempts SET started_ms=?,outcome=? WHERE run_id=? AND request_id=?',
                             (at_ms,outcome,run_id,rid))
        else:
            store.db.execute('UPDATE mobility_run_attempts SET finished_ms=?,outcome=? WHERE run_id=? AND request_id=?',
                             (at_ms,outcome,run_id,rid))
        store.db.commit()


def history(store, run_id):
    with store.lock:
        observers=store.db.execute('SELECT observer,observer_boot FROM mobility_run_observers WHERE run_id=? ORDER BY observer',(run_id,)).fetchall()
        if not observers: return None
        packet_count=store.db.execute('SELECT COUNT(*) FROM mobility_run_packets WHERE run_id=?',(run_id,)).fetchone()[0]
        observation_count=store.db.execute('SELECT COUNT(*) FROM mobility_run_observations WHERE run_id=?',(run_id,)).fetchone()[0]
        packets=store.db.execute("SELECT p.request_id,p.origin,p.origin_boot,p.seq,p.dst,p.created_at,c.packet_index,c.phase_index,c.expected_allow,EXISTS(SELECT 1 FROM mobility_run_observations o WHERE o.run_id=p.run_id AND o.request_id=p.request_id AND o.observer=p.dst AND o.kind='destination_received'),EXISTS(SELECT 1 FROM mobility_run_observations o WHERE o.run_id=p.run_id AND o.request_id=p.request_id AND o.observer=p.origin AND o.kind='source_admitted'),EXISTS(SELECT 1 FROM mobility_run_observations o WHERE o.run_id=p.run_id AND o.request_id=p.request_id AND o.observer=p.origin AND o.kind='source_submitted') FROM mobility_run_packets p LEFT JOIN mobility_run_packet_context c ON c.run_id=p.run_id AND c.request_id=p.request_id WHERE p.run_id=? ORDER BY p.created_at DESC,p.request_id DESC LIMIT 512",(run_id,)).fetchall()
        checks=store.db.execute('SELECT request_id,observer,checked_at,baseline_cursor,oldest_cursor,reader_gap_flag,window_relation,baseline_exact FROM mobility_run_gap_checks WHERE run_id=? ORDER BY checked_at DESC LIMIT 512',(run_id,)).fetchall()
        rows=store.db.execute('SELECT o.request_id,o.observer,o.observer_boot,o.kind,o.cursor,o.observed_at,o.cache_age_ms,o.cache_gap,m.board_at_ms,m.gap_scope,m.oldest_cursor,m.latest_cursor FROM mobility_run_observations o LEFT JOIN mobility_run_observation_meta m ON m.run_id=o.run_id AND m.request_id=o.request_id AND m.observer=o.observer AND m.kind=o.kind WHERE o.run_id=? ORDER BY o.observed_at DESC,o.observer,o.cursor DESC LIMIT 2048',(run_id,)).fetchall()
        route_attempts={r[0]:r for r in store.db.execute('SELECT request_id,observer,observer_boot,request,board_at_ms,observed_at,coverage,evidence_json FROM mobility_run_route_attempts WHERE run_id=? ORDER BY observed_at DESC LIMIT 512',(run_id,)).fetchall()}
        flows=dict(store.db.execute('SELECT request_id,flow_id FROM mobility_run_packet_flows WHERE run_id=?',(run_id,)).fetchall())
        attempts=store.db.execute('SELECT request_id,flow_id,packet_index,phase_index,origin,dst,started_ms,finished_ms,outcome FROM mobility_run_attempts WHERE run_id=? ORDER BY packet_index LIMIT 512',(run_id,)).fetchall()
    return {'run_id':run_id,'packet_count':packet_count,'observation_count':observation_count,
            'attempts':[dict(zip(('request_id','flow_id','packet_index','phase_index','origin','dst','started_ms','finished_ms','outcome'),a)) for a in attempts],
            'gap_checks':[dict(zip(('request_id','observer','checked_at','baseline_cursor','oldest_cursor','reader_gap_flag','window_relation','baseline_exact'),g)) for g in checks],
            'route_attempts':[dict(zip(('request_id','observer','observer_boot','route_request','board_at_ms','observed_at','coverage'),r[:7]),evidence=json.loads(r[7])) for r in route_attempts.values()],
            'packets_truncated':packet_count>len(packets),'observations_truncated':observation_count>len(rows),'observers':[dict(observer=o,observer_boot=b) for o,b in observers],
            'packets':[dict(zip(('request_id','origin','origin_boot','seq','dst','created_at','packet_index','phase_index'),p[:8]),flow_id=flows.get(p[0]),expected_allow=json.loads(p[8]) if p[8] else None,delivery='destination_received' if p[9] else 'unknown',source_observation='source_submitted' if p[11] else 'source_admitted' if p[10] else 'unknown',source_submission_observed=bool(p[11]),route_observation='route_discovery_failed' if p[0] in route_attempts else 'unknown') for p in packets],
            'observations':[dict(zip(('request_id','observer','observer_boot','kind','cursor','observed_at','cache_age_ms','cache_gap','board_at_ms','gap_scope','cache_oldest_cursor','cache_latest_cursor'),r),flow_id=flows.get(r[0]),evidence_source='reader_cache') for r in rows]}


class MobilityEvidence:
    """One bounded reader per observer. Cache SSH never takes controller/UART locks."""
    def __init__(self, store, client, run_id, boots, emit, *, baseline_cursors=None, observer_time_floors=None, retry_s=5, grace_s=30, ttl_s=90):
        self.store=store; self.client=client; self.run_id=run_id; self.boots=dict(boots); self.emit=emit
        self.retry_s=retry_s; self.grace_s=grace_s; self.ttl_s=ttl_s; self.baseline_cursors=dict(baseline_cursors or {})
        self.observer_time_floors=None if observer_time_floors is None else dict(observer_time_floors)
        self.lock=threading.Lock(); self.wake=threading.Event(); self.cancelled=threading.Event()
        self.items=collections.OrderedDict(); self.finished_at=None; self.threads=[]
        with store.lock:
            store.db.executemany('INSERT INTO mobility_run_observers VALUES(?,?,?)',[(run_id,o,b) for o,b in self.boots.items()]); store.db.commit()
        for observer in self.boots:
            t=threading.Thread(target=self._worker,args=(observer,),name='mobility-evidence-'+observer[-2:],daemon=True)
            self.threads.append(t); t.start()

    def submit(self, item):
        item=dict(item); now=time.monotonic()
        with self.store.lock:
            self.store.db.execute('INSERT INTO mobility_run_packets VALUES(?,?,?,?,?,?,?,?)',
                (self.run_id,item['request_id'],item['origin'],item['origin_boot'],item['seq'],item['dst'],item['payload_hex'],int(time.time()*1000)))
            self.store.db.execute('INSERT INTO mobility_run_packet_context VALUES(?,?,?,?,?)',
                (self.run_id,item['request_id'],item.get('packet_index'),item.get('phase_index'),json.dumps(item.get('expected_allow')) if item.get('expected_allow') is not None else None))
            if item.get('flow_id'):
                self.store.db.execute('INSERT INTO mobility_run_packet_flows VALUES(?,?,?)',(self.run_id,item['request_id'],item['flow_id']))
            self.store.db.commit()
        with self.lock:
            self.items[item['request_id']]=(item,now+self.ttl_s)
            while len(self.items)>512: self.items.popitem(last=False)
        self.wake.set()

    def finish(self):
        with self.lock: self.finished_at=time.monotonic()
        self.wake.set()

    def cancel(self):
        self.cancelled.set(); self.wake.set()

    def close(self):
        self.cancel()
        for thread in self.threads: thread.join()

    def _worker(self, observer):
        due={}; seen=set(); warned=set(); rotation=0; gap_next=0; route_session=None; route_disabled=False
        while not self.cancelled.is_set():
            now=time.monotonic()
            with self.lock:
                items=list(self.items.values()); finished=self.finished_at
            if finished is not None and now>=finished+self.grace_s: return
            available=[(item,expiry) for item,expiry in items if now<expiry and due.get(item['request_id'],0)<=now]
            if not available:
                self.wake.wait(.25); self.wake.clear(); continue
            item,expiry=available[rotation%len(available)]; rotation+=1; rid=item['request_id']
            due[rid]=now+self.retry_s
            try:
                args={'boot_id':self.boots[observer],'origin':item['origin'],'origin_boot':item['origin_boot'],
                      'seq':item['seq'],'dst':item['dst'],'payload_hex':item['payload_hex']}
                reply=self.client.call(observer,'cached_find',args,uuid.uuid4().hex,timeout=12)
                if self.cancelled.is_set(): return
                rows=reply.get('records'); age=reply.get('age_ms'); count=reply.get('match_count'); truncated=reply.get('matches_truncated')
                if (reply.get('ok') is not True or reply.get('cmd')!='cached_find' or reply.get('node_id')!=observer or
                    reply.get('observer')!=observer or reply.get('boot_id')!=self.boots[observer] or reply.get('source')!='reader_cache' or
                    type(reply.get('gap')) is not bool or type(age) is not int or not 0<=age<=30000 or
                    not isinstance(rows,list) or len(rows)>8 or type(count) is not int or count<len(rows) or
                    type(truncated) is not bool or truncated!=(count>len(rows))):
                    raise ValueError('cache_unavailable_or_stale')
                low=reply.get('oldest_cursor'); high=reply.get('latest_cursor')
                low=low if type(low) is int and 0<=low<=9007199254740991 else None
                high=high if type(high) is int and 0<=high<=9007199254740991 else None
                gap_scope='historical_window_or_capture_gap_unknown' if reply['gap'] else 'no_known_cache_gap'
                for row in rows:
                    if (not isinstance(row,dict) or type(row.get('cursor')) is not int or not 1<=row['cursor']<=9007199254740991 or
                        type(row.get('origin_boot')) is not int or type(row.get('seq')) is not int or
                        any(row.get(k)!=item[k] for k in ('origin','origin_boot','seq','dst','payload_hex'))):
                        raise ValueError('cache_identity_invalid')
                    kind=row.get('kind')
                    valid=(kind in ('source_admitted','source_submitted') and observer==item['origin'] or
                           kind in ('relay_received','relay_submitted') and observer not in (item['origin'],item['dst']) or
                           kind=='destination_received' and observer==item['dst'])
                    if not valid or (rid,kind) in seen: continue
                    stamp=int(time.time()*1000)
                    board_at=row.get('at_ms'); board_at=board_at if type(board_at) is int and 0<=board_at<=9007199254740991 else None
                    if self.observer_time_floors is not None:
                        floor=self.observer_time_floors.get(observer)
                        if floor is None or board_at is None or board_at<floor:
                            reason=('observer_clock_unavailable' if floor is None else 'record_time_unavailable' if board_at is None else 'record_before_preflight')
                            if (rid,reason) not in warned:
                                warned.add((rid,reason)); self.emit(self.run_id,'observation_incomplete',request_id=rid,observer=observer,reason=reason,coverage_state='unknown')
                            continue
                    self.store.add(row,observer,observed_at=stamp,source='tailnet_board')
                    with self.store.lock:
                        cur=self.store.db.execute('INSERT OR IGNORE INTO mobility_run_observations VALUES(?,?,?,?,?,?,?,?,?)',
                            (self.run_id,rid,observer,self.boots[observer],kind,row['cursor'],stamp,age,int(reply['gap'])))
                        inserted=cur.rowcount
                        if inserted:self.store.db.execute('INSERT OR IGNORE INTO mobility_run_observation_meta VALUES(?,?,?,?,?,?,?,?)',
                            (self.run_id,rid,observer,kind,board_at,gap_scope,low,high))
                        self.store.db.commit()
                    seen.add((rid,kind))
                    if inserted:
                        self.emit(self.run_id,kind,request_id=rid,observer=observer,observer_boot=self.boots[observer],
                                  origin=item['origin'],origin_boot=item['origin_boot'],seq=item['seq'],dst=item['dst'],
                                  cursor=row['cursor'],observed_at_ms=stamp,board_at_ms=board_at,evidence_source='reader_cache',cache_age_ms=age,record_gap=reply['gap'],
                                  gap_scope=gap_scope,cache_oldest_cursor=low,cache_latest_cursor=high,packet_index=item.get('packet_index'),phase_index=item.get('phase_index'),flow_id=item.get('flow_id'),coverage_state='unknown')
                # cached_find's gap includes after=0 history. Probe the reader flag separately,
                # after emitting any positive receipt; never delay or undo a real observation.
                if reply['gap'] and low is not None and low>=1 and time.monotonic()>=gap_next:
                    gap_next=time.monotonic()+15
                    base=self.baseline_cursors.get(observer)
                    exact=isinstance(base,dict) and base.get('exact') is True
                    baseline=base.get('cursor') if isinstance(base,dict) else base
                    if type(baseline) is not int or baseline<0: baseline=None
                    relation=('unknown' if baseline is None else 'baseline_approximate_window_unknown' if low>baseline+1 and not exact else 'run_window_evicted' if low>baseline+1 else 'window_covers_start' if low==1 else 'pre_run_history_outside_window')
                    reader_gap=True if low==1 else None
                    try:
                        probe=self.client.call(observer,'cached_records',{'boot_id':self.boots[observer],'after':low-1,'limit':1},uuid.uuid4().hex,timeout=12) if low>1 else None
                        if (probe is not None and probe.get('ok') is True and probe.get('cmd')=='cached_records' and probe.get('node_id')==observer and
                            probe.get('observer')==observer and probe.get('boot_id')==self.boots[observer] and probe.get('source')=='reader_cache' and
                            probe.get('oldest_cursor')==low and probe.get('after')==low and isinstance(probe.get('records'),list) and len(probe['records'])==1 and isinstance(probe['records'][0],dict) and probe['records'][0].get('cursor')==low and type(probe.get('gap')) is bool and
                            type(probe.get('age_ms')) is int and 0<=probe['age_ms']<=30000): reader_gap=probe['gap']
                    except (TailnetError,OSError,ValueError,TypeError): pass
                    checked=int(time.time()*1000)
                    with self.store.lock:
                        self.store.db.execute('INSERT OR REPLACE INTO mobility_run_gap_checks VALUES(?,?,?,?,?,?,?,?,?)',
                            (self.run_id,rid,observer,checked,baseline,low,None if reader_gap is None else int(reader_gap),relation,int(exact)))
                        self.store.db.commit()
                    self.emit(self.run_id,'cache_gap_diagnostic',request_id=rid,observer=observer,packet_index=item.get('packet_index'),
                              phase_index=item.get('phase_index'),baseline_cursor=baseline,cache_oldest_cursor=low,
                              window_relation=relation,baseline_exact=exact,reader_gap_flag=reader_gap,checked_at_ms=checked,coverage_state='unknown')
                if truncated and (rid,'truncated') not in warned:
                    warned.add((rid,'truncated')); self.emit(self.run_id,'observation_incomplete',request_id=rid,observer=observer,reason='cache_match_truncated')
            except (TailnetError,OSError,ValueError,TypeError,sqlite3.Error):
                if (rid,'unavailable') not in warned:
                    warned.add((rid,'unavailable')); self.emit(self.run_id,'observation_incomplete',request_id=rid,observer=observer,reason='cache_unavailable_or_stale')
            # Journal reads are source-only, asynchronous, read-only, and never take the sending lock.
            floor=self.observer_time_floors.get(observer) if self.observer_time_floors is not None else None
            if observer==item['origin'] and type(floor) is int and not route_disabled and (rid,'route_failed') not in seen and not self.cancelled.is_set():
                try:
                    route=self.client.call(observer,'route_packet_events',{'boot_id':self.boots[observer],
                        'after_ms':floor,'dst':item['dst'],'seq':item['seq'],'session':route_session},uuid.uuid4().hex,timeout=12)
                    if self.cancelled.is_set(): return
                    observed=observe_packet_reply(route,source=observer,source_boot=self.boots[observer],
                        destination=item['dst'],seq=item['seq'],barrier_ms=floor,session=route_session)
                    if observed.get('session') is not None: route_session=observed['session']
                    if observed['state']=='route_discovery_failed':
                        stamp=int(time.time()*1000)
                        with self.store.lock:
                            self.store.db.execute('INSERT OR IGNORE INTO mobility_run_route_attempts VALUES(?,?,?,?,?,?,?,?,?)',
                                (self.run_id,rid,observer,self.boots[observer],observed['request'],observed['board_at_ms'],stamp,'unknown',json.dumps(route,ensure_ascii=True,separators=(',',':'))))
                            self.store.db.commit()
                        seen.add((rid,'route_failed'))
                        self.emit(self.run_id,'route_discovery_failed',request_id=rid,observer=observer,observer_boot=self.boots[observer],
                            origin=item['origin'],origin_boot=item['origin_boot'],seq=item['seq'],dst=item['dst'],route_request=observed['request'],
                            board_at_ms=observed['board_at_ms'],observed_at_ms=stamp,packet_index=item.get('packet_index'),
                            phase_index=item.get('phase_index'),coverage_state='unknown',delivery='unknown')
                except (TailnetError,OSError,ValueError,TypeError,sqlite3.Error) as exc:
                    if 'invalid_or_unsupported_command' in str(exc): route_disabled=True
                    if (rid,'route_unavailable') not in warned:
                        warned.add((rid,'route_unavailable')); self.emit(self.run_id,'observation_incomplete',request_id=rid,observer=observer,reason='route_diagnostics_unavailable')
            # Avoid per-node rapid SSH churn even if a backlog has many packet identities.
            self.cancelled.wait(.25)
