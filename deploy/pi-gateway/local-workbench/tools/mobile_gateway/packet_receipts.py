"""Bounded, read-only destination evidence collection after a Tailscale send."""
import collections
import hashlib
import queue
import threading
import time
import uuid
from .tailnet import TailnetError, TailnetTransientError


class PacketReceiptCollector:
    def __init__(self, injector, store, *, deadline_s=90, call_timeout_s=12, retry_s=.5, max_pages=32, max_read_retries=3):
        self.injector=injector; self.store=store
        self.deadline_s=deadline_s; self.call_timeout_s=call_timeout_s; self.retry_s=retry_s; self.max_pages=max_pages; self.max_read_retries=max_read_retries
        self.stop=threading.Event(); self.jobs=queue.Queue(maxsize=16); self.lock=threading.Lock()
        self.states=collections.OrderedDict()
        # At most two simultaneous lookups; a missing first receipt cannot monopolize the queue.
        self.workers=[threading.Thread(target=self._run,name='tailnet-packet-receipts-%d'%i,daemon=True) for i in range(2)]
        for worker in self.workers: worker.start()

    def _state(self, rid, state, reason=None, *, read_attempts=None, cache_history_gap=None):
        with self.lock:
            old=self.states.get(rid,{})
            now=time.monotonic()
            self.states[rid]={'state':state,'reason':reason,'_started':old.get('_started',now),
                              '_finished':now if state in ('unknown','observed') else None,
                              'read_attempts':old.get('read_attempts',0) if read_attempts is None else read_attempts,
                              'cache_history_gap':old.get('cache_history_gap',False) if cache_history_gap is None else cache_history_gap}
            self.states.move_to_end(rid)
            while len(self.states)>128:
                self.states.popitem(last=False)

    def status(self, rid):
        with self.lock:
            value=self.states.get(rid)
            if not value: return None
            result=dict(value); start=result.pop('_started'); end=result.pop('_finished')
            result['elapsed_ms']=max(0,int(((end if end is not None else time.monotonic())-start)*1000))
            return result

    def enqueue(self, result, payload_hex, *, request_id, origin, dst):
        if not isinstance(result,dict) or result.get('transport')!='tailscale':
            return
        if (result.get('accepted') is not True or result.get('request_id') != request_id or
                result.get('origin') != origin or result.get('dst') != dst or
                result.get('payload_sha256') != hashlib.sha256(bytes.fromhex(payload_hex)).hexdigest() or
                type(result.get('origin_boot')) is not int or not 1<=result['origin_boot']<=0xffffffff or
                type(result.get('seq')) is not int or not 1<=result['seq']<=0xffffffff):
            self._state(request_id,'unknown','invalid_accepted_identity'); return False
        start=result.get('receipt_start')
        legacy=result.get('receipt_strategy') in ('cache_or_legacy_after_send','legacy_after_send') and start is None
        if legacy: start={'cursor':0,'boot_id':None}
        if (not isinstance(start,dict) or type(start.get('cursor')) is not int or
                not 0<=start['cursor']<=9007199254740991 or (not legacy and (type(start.get('boot_id')) is not int or
                                 not 1<=start['boot_id']<=0xffffffff))):
            self._state(request_id,'unknown','cursor_unavailable'); return False
        job={'legacy':legacy,'cursor':start['cursor'],'dest_boot':start['boot_id'], 'request_id':result['request_id'],'origin':result['origin'],'dst':result['dst'],
             'origin_boot':result['origin_boot'],'seq':result['seq'],'payload_hex':payload_hex.lower(),
             'expires':time.monotonic()+self.deadline_s}
        with self.lock:
            prior=self.states.get(request_id)
            if prior and prior['state'] in ('pending','collecting','observed'): return False
            self.states[request_id]={'state':'pending','reason':None,'_started':time.monotonic(),
                                     '_finished':None,'read_attempts':0}
            self.states.move_to_end(request_id)
            while len(self.states)>128: self.states.popitem(last=False)
        try: self.jobs.put_nowait(job); return True
        except queue.Full: self._state(job['request_id'],'unknown','queue_full'); return False

    def close(self):
        self.stop.set()
        for worker in self.workers: worker.join()

    def _run(self):
        while not self.stop.is_set():
            try: job=self.jobs.get(timeout=.2)
            except queue.Empty: continue
            try: self._collect(job)
            except Exception: self._state(job['request_id'],'unknown','collector_error')
            finally: self.jobs.task_done()

    def _collect(self, job):
        rid=job['request_id']; deadline=job['expires']; cursor=job['cursor']; boot=job['dest_boot']; gap=False
        self._state(rid,'collecting')
        pages=0; attempts=0; retries=0; mode='discover' if job['legacy'] else 'legacy'; backfill=None; accelerated=False; cache_stale=False
        while pages<self.max_pages:
            remaining=deadline-time.monotonic()
            if self.stop.is_set() or remaining<=0:
                self._state(rid,'unknown','deadline_or_stop' if self.stop.is_set() else 'record_gap' if gap else 'read_retry_exhausted' if retries else 'destination_cache_stale' if cache_stale else 'cache_scan_incomplete' if mode in ('cache','lookup') else 'legacy_scan_incomplete' if job['legacy'] else 'deadline_or_stop'); return
            # Serialize with injection / mobility reservation to avoid starving an active lease.
            needs_lock=mode not in ('cache','lookup')
            if needs_lock and not self.injector.receipt_lock.acquire(timeout=min(.2,remaining)):
                continue
            try:
                if self.stop.is_set() or time.monotonic()>=deadline:
                    self._state(rid,'unknown','deadline_or_stop' if self.stop.is_set() else 'record_gap' if gap else 'read_retry_exhausted' if retries else 'destination_cache_stale' if cache_stale else 'cache_scan_incomplete' if mode in ('cache','lookup') else 'legacy_scan_incomplete' if job['legacy'] else 'deadline_or_stop'); return
                if not self.injector.lock.acquire(timeout=min(.2,max(.001,deadline-time.monotonic()))):
                    continue
                try:
                    busy=needs_lock and self.injector.mobility_owner is not None
                finally:
                    self.injector.lock.release()
                if busy:
                    reply=None
                else:
                    try:
                        config=self.injector.config()
                        if config['transport']!='tailscale':
                            self._state(rid,'unknown','transport_changed'); return
                        client=self.injector.tailnet_factory(config['tailnet_config'])
                    except (TailnetError,ValueError,OSError,KeyError):
                        self._state(rid,'unknown','destination_config_invalid'); return
                    try:
                        attempts+=1
                        if mode!='lookup': pages+=1
                        self._state(rid,'collecting',read_attempts=attempts)
                        cmd='info' if mode=='discover' else 'cached_find' if mode=='lookup' else 'cached_records' if mode=='cache' else 'field_records'
                        args={} if mode=='discover' else {'boot_id':boot,'origin':job['origin'],'origin_boot':job['origin_boot'],
                              'seq':job['seq'],'dst':job['dst'],'payload_hex':job['payload_hex']} if mode=='lookup' else {'boot_id':boot,'after':cursor,'limit':8} if mode=='cache' else {'after':cursor,'limit':8}
                        reply=client.call(job['dst'],cmd,args,uuid.uuid4().hex,
                                          timeout=min(self.call_timeout_s,max(.1,deadline-time.monotonic())))
                        if retries: self._state(rid,'collecting')
                        retries=0
                    except TailnetTransientError:
                        retries+=1
                        if retries>self.max_read_retries or pages>=self.max_pages:
                            self._state(rid,'unknown','read_retry_exhausted'); return
                        reply=None
                        self._state(rid,'collecting','read_retrying')
                    except TailnetError as exc:
                        message=str(exc)
                        if mode in ('lookup','cache') and message=='remote rejected: invalid_or_unsupported_command':
                            mode='cache' if mode=='lookup' else 'legacy'; reply=None
                            self._state(rid,'collecting','lookup_unsupported' if mode=='cache' else 'legacy_cache_unsupported')
                        else:
                            if 'identity missing or mismatched' in message:
                                reason='destination_identity_mismatch'
                            elif message in ('remote rejected: board_identity_unverified','remote rejected: board_reply_unverified',
                                             'remote rejected: cache_identity_or_boot_unavailable'):
                                reason='destination_identity_unverified'
                            elif message=='remote rejected: cache_unavailable':
                                reason='destination_cache_unavailable'
                            elif message.startswith('remote rejected'):
                                reason='destination_rejected'
                            elif 'not in local tailnet mapping' in message or 'invalid control request' in message:
                                reason='destination_config_invalid'
                            elif 'invalid tailnet reply' in message:
                                reason='destination_reply_invalid'
                            else:
                                reason='destination_read_failed'
                            self._state(rid,'unknown',reason); return
                    except (ValueError,OSError):
                        self._state(rid,'unknown','destination_read_failed'); return
            finally:
                if needs_lock: self.injector.receipt_lock.release()
            # A completed read is still valid evidence even when the deadline elapsed
            # during the read; the deadline only prevents starting another operation.
            if (self.stop.is_set() or time.monotonic()>=deadline) and reply is None:
                self._state(rid,'unknown','deadline_or_stop' if self.stop.is_set() else 'record_gap' if gap else 'read_retry_exhausted' if retries else 'destination_cache_stale' if cache_stale else 'cache_scan_incomplete' if mode in ('cache','lookup') else 'legacy_scan_incomplete' if job['legacy'] else 'deadline_or_stop'); return
            if reply is None:
                pause=self.retry_s*min(4,2**max(0,retries-1))
                self.stop.wait(min(pause,max(0,deadline-time.monotonic()))); continue
            if mode=='discover':
                discovered=reply.get('boot_id')
                if type(discovered) is not int or not 1<=discovered<=0xffffffff:
                    self._state(rid,'unknown','destination_identity_unverified'); return
                boot=discovered; mode='lookup'; continue
            if mode in ('cache','lookup'):
                age=reply.get('age_ms')
                if type(age) is not int or age<0 or age>30000:
                    cache_stale=True
                    self._state(rid,'collecting','destination_cache_stale')
                    self.stop.wait(min(self.retry_s,max(0,deadline-time.monotonic()))); continue
                cache_stale=False
                if (reply.get('source')!='reader_cache' or reply.get('observer')!=job['dst'] or
                        reply.get('boot_id')!=boot or type(reply.get('gap')) is not bool):
                    self._state(rid,'unknown','destination_reply_invalid'); return
                if mode=='lookup':
                    # cached_find scans the retained window, and its gap may predate
                    # this request: preserve it separately rather than infer this
                    # packet was missed or let it override a positive match.
                    if reply['gap']:
                        self._state(rid,'collecting',cache_history_gap=True)
                    rows=reply.get('records'); count=reply.get('match_count'); truncated=reply.get('matches_truncated')
                    if (not isinstance(rows,list) or len(rows)>8 or type(count) is not int or count<len(rows) or
                            type(truncated) is not bool or truncated!=(count>len(rows))):
                        self._state(rid,'unknown','destination_reply_invalid'); return
                    for row in rows:
                        if (not isinstance(row,dict) or type(row.get('cursor')) is not int or row['cursor']<=0 or
                                any(row.get(k)!=job[k] for k in ('origin','origin_boot','seq','dst','payload_hex'))):
                            self._state(rid,'unknown','destination_reply_invalid'); return
                        if row.get('kind')!='destination_received': continue
                        try: self.store.add(row,job['dst'],source='tailnet_board')
                        except (ValueError,TypeError):
                            self._state(rid,'unknown','invalid_destination_record'); return
                        self._state(rid,'observed',None); return
                    if truncated:
                        self._state(rid,'unknown','cache_match_truncated'); return
                    self._state(rid,'collecting','awaiting_destination_record')
                    self.stop.wait(min(max(2,self.retry_s),max(0,deadline-time.monotonic()))); continue
            current_boot=reply.get('boot_id'); rows=reply.get('records'); after=reply.get('after')
            if (type(current_boot) is not int or not 1<=current_boot<=0xffffffff or
                    (boot is not None and boot!=current_boot) or not isinstance(rows,list) or len(rows)>8 or
                    type(after) is not int or not cursor<=after<=9007199254740991):
                self._state(rid,'unknown','invalid_records_or_restart'); return
            last=cursor
            for row in rows:
                if (not isinstance(row,dict) or type(row.get('cursor')) is not int or
                        not last < row['cursor'] <= after):
                    self._state(rid,'unknown','invalid_record_cursor'); return
                last=row['cursor']
            if last!=after:
                self._state(rid,'unknown','invalid_record_cursor'); return
            boot=current_boot; gap=gap or reply.get('truncated') is True or (mode=='cache' and reply.get('gap') is True)
            for row in rows:
                if row.get('kind')!='destination_received': continue
                if (row.get('origin')!=job['origin'] or row.get('origin_boot')!=job['origin_boot'] or
                        row.get('seq')!=job['seq'] or row.get('dst')!=job['dst'] or
                        row.get('payload_hex')!=job['payload_hex']):
                    continue
                try: self.store.add(row,job['dst'],source='tailnet_board')
                except (ValueError,TypeError):
                    self._state(rid,'unknown','invalid_destination_record'); return
                self._state(rid,'observed','record_gap' if gap else None); return
            previous=cursor; cursor=after
            if mode=='cache' and not accelerated:
                accelerated=True
                latest=reply.get('latest_cursor')
                if type(latest) is int and after+16<latest<=9007199254740991:
                    backfill=after; cursor=latest-16; gap=True
            elif mode=='cache' and backfill is not None and not rows:
                cursor=backfill; backfill=None
            if not rows or cursor==previous:
                self.stop.wait(min(self.retry_s,max(0,deadline-time.monotonic())))
        self._state(rid,'unknown','page_limit_or_record_gap' if gap else 'destination_cache_stale' if cache_stale else 'cache_scan_incomplete' if mode in ('cache','lookup') else 'legacy_scan_incomplete' if job['legacy'] else 'page_limit')
