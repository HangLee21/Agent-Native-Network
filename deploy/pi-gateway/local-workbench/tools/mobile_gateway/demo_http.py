"""Isolated local HTTP adapter; not a replacement for the Studio service."""
import argparse
import json
import os
import re
import signal
import sqlite3
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from .demo_once import run
from . import phase_demo, phase_receipts
from .tailnet_frozen import TailnetClient
from .control_guard import ControlGuard, ControlBusy

class Coordinator:
    def __init__(self, directory, factory, *, control_dir=None, receipt_budget=45, receipt_interval=3):
        self.directory=Path(directory); self.factory=factory
        self.receipt_budget=receipt_budget; self.receipt_interval=receipt_interval
        self.lock=threading.Lock(); self.active=None; self.results={}; self.phase_results={}; self.phase_stops={};self.phase_collectors={}
        self.latch=self.directory/'.demo-unresolved'
        self.shared_guard=ControlGuard(control_dir if control_dir is not None else directory)
        self.recovery_required=self.latch.exists()
    def _reserve(self,rid):
        if self.active is not None or self.recovery_required: raise ValueError('busy_or_recovery_required')
        try: self.shared_guard.acquire()
        except ControlBusy: raise ValueError('busy_or_recovery_required') from None
        try:
            with self.latch.open('x',encoding='utf-8') as stream:
                stream.write(json.dumps({'request_id':rid}));stream.flush();os.fsync(stream.fileno())
        except OSError:
            self.recovery_required=True
            raise ValueError('busy_or_recovery_required') from None
        self.active=rid;self.recovery_required=True
    def _settle(self,confirmed):
        if confirmed:
            try: self.latch.unlink()
            except OSError: confirmed=False
        if confirmed:
            try: self.shared_guard.release()
            except ControlBusy: confirmed=False
        self.recovery_required=not confirmed
        if confirmed: self.active=None
    def service_status(self):
        with self.lock:
            recovery=self.recovery_required or self.latch.exists()
            active=self.active is not None or self.shared_guard.busy()
            state='recovery_required' if recovery and not active else 'busy' if active else 'idle'
            return {'service':'legacy_phase_demo','state':state,'current_service_idle':not active and not recovery,
                    'recovery_required':recovery,'remote_phase_barrier':False}
    def start_phase(self,body):
        phase_demo.validate(body)
        rid=body['request_id']; db=self.directory/(rid+'.phase.sqlite')
        with self.lock:
            if db.exists() or rid in self.phase_results: raise ValueError('request_id_already_used')
            self._reserve(rid)
            stop=threading.Event(); self.phase_stops[rid]=stop
            self.phase_results[rid]={'request_id':rid,'state':'running','restoration':'not_started','phase':None,
                'mode':'legacy_phase_demo','events':[],'remote_phase_barrier':False,'receipt_collection':{'state':'unavailable','pending':0}}
        def receipt_event(event):
            with self.lock: self.phase_results[rid]['events'].append(event)
        try:
            collector=phase_receipts.Collector(self.directory/(rid+'.receipts.sqlite'),self.factory,
                body['payload_hex'].lower(),receipt_event,budget=self.receipt_budget,interval=self.receipt_interval)
            with self.lock:self.phase_collectors[rid]=collector
        except Exception: collector=None
        def emit(event):
            with self.lock:
                result=self.phase_results[rid]; result['events'].append(event)
                if event['kind']=='phase_transitioning': result['phase']=event['phase'];result['phase_state']='transitioning'
                elif event['kind']=='phase_applied': result['phase']=event['phase'];result['phase_state']='applied_expected_only'
                elif event['kind']=='restoration_started': result['restoration']='restoring'
                elif event['kind']=='finished': result['phase_state']='restoration_finalizing'
            if event['kind']=='source_accepted':
                try: accepted=collector is not None and collector.add(event)
                except Exception: accepted=False
                if not accepted:
                    receipt_event({'kind':'destination_unknown','request_id':event['request_id'],'flow_id':event['flow_id'],
                                   'phase':event['phase'],'dst':event['dst'],'reason':'receipt_collector_unavailable_or_full'})
        def worker():
            outcome=None
            try: outcome=phase_demo.run(self.factory,db,body,stop=stop,emit=emit)
            except Exception:
                with self.lock: self.phase_results[rid].update(state='unknown',restoration='unknown')
            finally:
                if collector is not None:
                    try: collector.finish()
                    except Exception:
                        with self.lock:self.phase_collectors.pop(rid,None)
                with self.lock:
                    confirmed=isinstance(outcome,dict) and outcome.get('restoration') in ('restored','not_needed') and outcome.get('journal_failed') is False
                    self._settle(confirmed);self.phase_stops.pop(rid,None)
                    result=self.phase_results[rid]
                    if isinstance(outcome,dict): result.update(state=outcome['state'],restoration=outcome['restoration'])
                    else: result.update(state='unknown',restoration='unknown')
                    result['recovery_required']=self.recovery_required
                    if self.recovery_required: result['restoration']='unknown'
        threading.Thread(target=worker,daemon=True).start()
        return {'request_id':rid,'state':'running','mode':'legacy_phase_demo'}
    def phase_status(self,rid):
        with self.lock:
            result=self.phase_results.get(rid)
            idle=self.active is None and not self.recovery_required and not self.latch.exists() and not self.shared_guard.busy()
            if result is not None:
                value=json.loads(json.dumps(result));collector=self.phase_collectors.get(rid)
            else: value=None;collector=None
        if value is not None:
            if collector is not None:value['receipt_collection']=collector.status()
            value['current_service_idle']=idle
            return value
        if not re.fullmatch(r'[A-Za-z0-9_-]{8,64}',rid): return {'request_id':rid,'state':'not_found'}
        db=self.directory/(rid+'.phase.sqlite')
        if db.exists() and idle:
            try:
                connection=sqlite3.connect(db.resolve().as_uri()+'?mode=ro',uri=True,timeout=2)
                try: rows=connection.execute('SELECT kind,value FROM events ORDER BY seq LIMIT 4097').fetchall()
                finally: connection.close()
                if not rows or len(rows)>4096: raise ValueError('invalid event history')
                events=[]
                for kind,raw in rows:
                    if not isinstance(raw,str) or len(raw)>131072: raise ValueError('invalid event')
                    item=json.loads(raw)
                    if not isinstance(item,dict) or item.get('kind')!=kind: raise ValueError('invalid event')
                    events.append(item)
                last=events[-1]
                if (last.get('kind')!='finished' or last.get('state') not in ('completed','stopped','failed') or
                    last.get('restoration') not in ('restored','not_needed') or last.get('remote_phase_barrier') is not False or
                    any(e.get('kind')=='send_unknown' for e in events[:-1])):
                    raise ValueError('terminal restoration not verified')
                if last['restoration']=='restored' and not any(e.get('kind')=='restoration_started' for e in events[:-1]):
                    raise ValueError('restoration start missing')
                if last['restoration']=='not_needed' and any(e.get('kind') in ('filter_dispatch_reserved','send_dispatch_reserved') for e in events[:-1]):
                    raise ValueError('unresolved dispatched operation')
                # A historical event records what that service observed; it is not a
                # fresh claim about external clients or current hardware.
                with self.lock: idle=self.active is None and not self.recovery_required and not self.latch.exists() and not self.shared_guard.busy()
                if not idle: raise ValueError('service became busy')
                return {'request_id':rid,'state':last['state'],'restoration':last['restoration'],'mode':'legacy_phase_demo',
                        'events':events,'remote_phase_barrier':False,'recovery_required':False,
                        'current_service_idle':True,'status_source':'historical_journal',
                        'receipt_collection':{'state':'unavailable','pending':0}}
            except (OSError,sqlite3.Error,ValueError,TypeError): pass
        return {'request_id':rid,'state':'unknown_after_restart' if db.exists() else 'not_found',
                'restoration':'unknown','mode':'legacy_phase_demo','events':[],'remote_phase_barrier':False,
                'recovery_required':self.recovery_required or self.latch.exists(),'current_service_idle':idle}
    def stop_phase(self,rid):
        with self.lock:
            stop=self.phase_stops.get(rid)
            if stop is None: raise ValueError('not_running')
            stop.set();self.phase_results[rid]['state']='stopping'
            return {'request_id':rid,'state':'stopping','mode':'legacy_phase_demo'}
    def start(self, body):
        if not isinstance(body, dict) or set(body) != {'request_id','flows'}:
            raise ValueError('invalid_request')
        rid=body['request_id']
        if not isinstance(rid,str) or not re.fullmatch(r'[A-Za-z0-9_-]{8,64}',rid):
            raise ValueError('invalid_request_id')
        if not isinstance(body['flows'],list) or len(body['flows'])!=2 or any(not isinstance(f,dict) or set(f)!={'src','dst','payload_hex'} for f in body['flows']):
            raise ValueError('invalid_flows')
        db=self.directory/(rid+'.sqlite')
        with self.lock:
            if db.exists() or rid in self.results: raise ValueError('request_id_already_used')
            self._reserve(rid); self.results[rid]={'request_id':rid,'state':'running','flows':[]}
        def worker():
            try:
                flows=run(self.factory,db,body['flows'])
                for flow in flows:
                    if flow['state']=='source_accepted': flow['destination_status']='collecting'
                state='completed' if all(f['state']=='source_accepted' for f in flows) else 'unknown'
                result={'request_id':rid,'state':state,'flows':flows}
            except Exception:
                result={'request_id':rid,'state':'failed_or_unknown','flows':[], 'reason':'check_evidence_do_not_retry'}
            with self.lock:
                self.results[rid]=result; self._settle(result['state']=='completed')
                if self.recovery_required: self.results[rid]['recovery_required']=True
            for index, flow in enumerate(result['flows']):
                if flow['state']=='source_accepted':
                    threading.Thread(target=self._collect, args=(rid,index,body['flows'][index]['payload_hex'].lower(),db),daemon=True).start()
        threading.Thread(target=worker,daemon=True).start()
        return {'request_id':rid,'state':'running','flows':[]}
    def _collect(self, rid, index, payload, db):
        with self.lock: flow=dict(self.results[rid]['flows'][index])
        args={'boot_id':flow['destination_boot_preflight'],'origin':flow['src'],
              'origin_boot':flow['origin_boot'],'seq':flow['seq'],'dst':flow['dst'],'payload_hex':payload}
        deadline=time.monotonic()+self.receipt_budget; reason='not_observed'; evidence=None; gap_scope=None
        while time.monotonic()<deadline:
            try:
                reply=self.factory().call(flow['dst'],'cached_find',args,uuid.uuid4().hex,
                    timeout=min(12,max(.1,deadline-time.monotonic())))
                rows=reply.get('records'); age=reply.get('age_ms'); count=reply.get('match_count'); truncated=reply.get('matches_truncated')
                if (reply.get('ok') is not True or reply.get('cmd')!='cached_find' or
                    reply.get('node_id')!=flow['dst'] or reply.get('observer')!=flow['dst'] or
                    reply.get('boot_id')!=args['boot_id'] or reply.get('source')!='reader_cache' or
                    type(reply.get('gap')) is not bool or type(age) is not int or not 0<=age<=30000 or
                    not isinstance(rows,list) or len(rows)>8 or type(count) is not int or count<len(rows) or
                    type(truncated) is not bool or truncated!=(count>len(rows))):
                    reason='cache_unavailable_stale_or_identity_invalid'
                else:
                    gap_scope='history_or_capture_gap_unknown' if reply['gap'] else 'no_known_cache_gap'
                    reason='history_or_capture_gap_unknown' if reply['gap'] else 'not_observed'
                    for row in rows:
                        if (not isinstance(row,dict) or type(row.get('cursor')) is not int or not 1<=row['cursor']<=9007199254740991 or
                            type(row.get('origin_boot')) is not int or type(row.get('seq')) is not int or
                            any(row.get(k)!=args[k] for k in ('origin','origin_boot','seq','dst','payload_hex'))):
                            reason='cache_record_identity_invalid'; break
                        if row.get('kind')=='destination_received':
                            evidence={'observer':flow['dst'],'observer_boot':args['boot_id'],
                                      'cursor':row['cursor'],'cache_age_ms':age,'cache_gap':reply['gap'],
                                      'source':'reader_cache','kind':'destination_received',
                                      'observed_at_ms':int(time.time()*1000)}
                            break
                    if evidence: break
            except Exception:
                reason='destination_read_unavailable'
            time.sleep(min(self.receipt_interval,max(0,deadline-time.monotonic())))
        update={'destination_status':'observed' if evidence else 'unconfirmed',
                'destination_reason':None if evidence else reason,'destination_evidence':evidence,
                'destination_gap_scope':gap_scope}
        with self.lock:
            stored={**self.results[rid]['flows'][index],**update}
        # Receipt evidence is additional to the already-reserved source result.
        try:
            conn=sqlite3.connect(db,timeout=5)
            try:
                conn.execute('UPDATE flows SET result=? WHERE request_id=?',(json.dumps(stored),flow['request_id']))
                conn.commit()
            finally:
                conn.close()
        except sqlite3.Error:
            pass  # in-memory observation remains available; restart is explicitly unknown
        with self.lock:
            self.results[rid]['flows'][index].update(update)
    def status(self,rid):
        with self.lock:
            active=self.results.get(rid)
            if active is not None: return active
        if not isinstance(rid,str) or not re.fullmatch(r'[A-Za-z0-9_-]{8,64}',rid):
            return {'request_id':rid,'state':'not_found','flows':[]}
        db=self.directory/(rid+'.sqlite')
        if not db.exists(): return {'request_id':rid,'state':'not_found','flows':[]}
        try:
            connection=sqlite3.connect(db.resolve().as_uri()+'?mode=ro',uri=True,timeout=2)
            try:
                rows=connection.execute('SELECT request_id,src,dst,payload_sha256,state,result FROM flows ORDER BY rowid').fetchall()
            finally: connection.close()
            if len(rows)!=2: raise ValueError('invalid evidence')
            flows=[]
            for request_id,src,dst,digest,state,result in rows:
                if (not isinstance(request_id,str) or not re.fullmatch(r'[A-Za-z0-9_-]{8,64}',request_id) or
                    not isinstance(src,str) or not isinstance(dst,str) or
                    not re.fullmatch(r'(?:[0-9a-f]{2}:){5}[0-9a-f]{2}',src) or
                    not re.fullmatch(r'(?:[0-9a-f]{2}:){5}[0-9a-f]{2}',dst) or
                    not isinstance(digest,str) or not re.fullmatch(r'[0-9a-f]{64}',digest)):
                    raise ValueError('invalid identity')
                value=json.loads(result) if result else {}
                if not isinstance(value,dict) or any(k in value and value[k]!=v for k,v in
                    (('request_id',request_id),('src',src),('dst',dst),('payload_sha256',digest),('state',state))):
                    raise ValueError('inconsistent evidence')
                flow={'request_id':request_id,'src':src,'dst':dst,'payload_sha256':digest,**value}
                if state=='source_accepted' and type(flow.get('origin_boot')) is int and 1<=flow['origin_boot']<=0xffffffff and type(flow.get('seq')) is int and 1<=flow['seq']<=0xffffffff:
                    flow['state']='source_accepted'
                    if flow.get('destination_status') not in ('observed','unconfirmed'):
                        flow.update(destination_status='unconfirmed',destination_reason='collector_stopped_after_restart',destination_evidence=None)
                else:
                    flow.update(state='unknown',destination_status='unconfirmed',destination_reason='previous_result_unconfirmed')
                flows.append(flow)
            if len({f['request_id'] for f in flows})!=2 or len({node for f in flows for node in (f['src'],f['dst'])})!=4:
                raise ValueError('invalid flows')
            state='completed' if all(f['state']=='source_accepted' for f in flows) else 'unknown_after_restart'
            return {'request_id':rid,'state':state,'flows':flows}
        except (OSError,sqlite3.Error,ValueError,TypeError):
            return {'request_id':rid,'state':'unknown_after_restart','flows':[]}

def make_handler(coordinator):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'
        def respond(self,code,value):
            raw=json.dumps(value).encode(); self.send_response(code)
            self.send_header('Content-Type','application/json'); self.send_header('Content-Length',str(len(raw))); self.end_headers(); self.wfile.write(raw)
        def do_POST(self):
            phase_start=self.path=='/api/v1/demo/multi-phase'
            stop_match=re.fullmatch(r'/api/v1/demo/multi-phase/([A-Za-z0-9_-]{8,64})/stop',self.path)
            if self.path!='/api/v1/demo/dual-once' and not phase_start and not stop_match: return self.respond(404,{'error':'not_found'})
            try:
                if self.headers.get('Origin') or self.headers.get_content_type() != 'application/json':
                    raise ValueError('proxy_only')
                size=int(self.headers.get('Content-Length','0'))
                if not 0<size<=4096: raise ValueError('invalid_body')
                body=json.loads(self.rfile.read(size))
                if stop_match:
                    if body!={}: raise ValueError('invalid_body')
                    result=coordinator.stop_phase(stop_match.group(1))
                else:
                    result=coordinator.start_phase(body) if phase_start else coordinator.start(body)
                self.respond(202,result)
            except (ValueError,TypeError,UnicodeError): self.respond(400,{'error':'request_rejected'})
        def do_GET(self):
            if self.path=='/__local_workbench_ready':
                return self.respond(200,{'nonce':os.environ.get('LOCAL_WORKBENCH_NONCE'),'pid':os.getpid(),'role':'demo'})
            if self.path=='/api/v1/demo/multi-phase/service-status':
                return self.respond(200,coordinator.service_status())
            phase_match=re.fullmatch(r'/api/v1/demo/multi-phase/([A-Za-z0-9_-]{8,64})',self.path)
            if phase_match:
                result=coordinator.phase_status(phase_match.group(1));return self.respond(404 if result['state']=='not_found' else 200,result)
            match=re.fullmatch(r'/api/v1/demo/dual-once/([A-Za-z0-9_-]{8,64})',self.path)
            if not match: return self.respond(404,{'error':'not_found'})
            result=coordinator.status(match.group(1)); self.respond(404 if result['state']=='not_found' else 200,result)
        def log_message(self,*args): pass
    return Handler

def main():
    p=argparse.ArgumentParser(); p.add_argument('--mapping',required=True); p.add_argument('--evidence-dir',required=True)
    p.add_argument('--port',required=True,type=int); p.add_argument('--control-dir',required=True,type=Path,
        help='same private state directory used by Studio --state-dir')
    p.add_argument('--execute',required=True,action='store_true'); a=p.parse_args()
    directory=Path(a.evidence_dir)
    if not directory.is_dir(): p.error('evidence directory must already exist')
    if not a.control_dir.is_dir(): p.error('control directory must already exist')
    coordinator=Coordinator(directory,lambda:TailnetClient(a.mapping),control_dir=a.control_dir)
    server=ThreadingHTTPServer(('127.0.0.1',a.port),make_handler(coordinator))
    stopping=threading.Event()
    def halt(*_):
        if stopping.is_set():return
        stopping.set()
        def drain():
            with coordinator.lock:
                for event in coordinator.phase_stops.values(): event.set()
            while True:
                with coordinator.lock:
                    stage_active=bool(coordinator.phase_stops)
                    dual_active=any(v.get('state')=='running' for v in coordinator.results.values())
                if not stage_active and not dual_active:break
                time.sleep(.1)
            server.shutdown()
        threading.Thread(target=drain,daemon=True).start()
    signal.signal(signal.SIGTERM,halt)
    if hasattr(signal,'SIGBREAK'):signal.signal(signal.SIGBREAK,halt)
    try:server.serve_forever()
    finally:server.server_close()

if __name__=='__main__': main()
