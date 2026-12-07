"""Real mobility scheduler; hardware writes require a verified recovery adapter."""
import copy
import collections
import concurrent.futures
import hashlib
import math
import json
import re
import threading
import time
import uuid
from .tailnet import MAC, TailnetError, receipt_cursor
from .mobility_receipts import MobilityEvidence, init_schema, history, record_attempt, update_attempt
from .inject import InjectCancelled

LEASE_MS = 120000
SSH_BOUND_S = 12
MANUAL_SETTLE_S = 3
MANUAL_HOLD_S = 15
MANUAL_LIMIT_S = 120
# Fail closed until the Pi controller enforces lease and phase identity at send.
MULTIFLOW_REMOTE_SAFE = False


def renewal_delay(node_count):
    return max(.1, LEASE_MS/1000 - (node_count+1)*SSH_BOUND_S - min(5,LEASE_MS/10000))


class TailnetFilterLease:
    """M-072 lease: Pi persists restoration and enforces expiry."""
    def preflight(self,info):
        caps=info.get('tailnet_control')
        if (not isinstance(caps,dict) or caps.get('filter_lease_supported') is not True or
                caps.get('lease_state') != 'none' or caps.get('lease_id') is not None or
                type(caps.get('ttl_max_ms')) is not int or caps['ttl_max_ms'] < LEASE_MS):
            raise ValueError('filter_restore_unavailable: verified remote recovery lease required')
    def apply(self,client,mac,run,allow):
        result=client.call(mac,'link_filter',{'allow':allow,'lease_id':run,'ttl_ms':LEASE_MS},uuid.uuid4().hex)
        if result.get('ok') is not True or result.get('cmd') != 'link_filter':
            raise ValueError('filter application unconfirmed')
    def release(self,client,mac,run):
        try:
            client.call(mac,'link_filter',{'clear':True,'lease_id':run},uuid.uuid4().hex)
        except TailnetError:
            # The reader may already have restored after an uncertain write; verify below.
            pass
        info=client.call(mac,'info',{},uuid.uuid4().hex)
        caps=info.get('tailnet_control')
        if info.get('link_filter_enabled') is not False or not isinstance(caps,dict) or caps.get('lease_state') != 'none':
            raise ValueError('filter restoration unconfirmed')


def compile_script(script, configured):
    if not isinstance(script,dict) or not isinstance(script.get('nodes'),list) or not isinstance(script.get('timeline'),list):
        raise ValueError('script requires nodes and timeline')
    nodes=script['nodes']; steps=script['timeline']; tick=script.get('tick_ms',1000)
    if not 1<=len(nodes)<=32 or not 1<=len(steps)<=256 or type(tick) is not int or not 1000<=tick<=60000:
        raise ValueError('invalid nodes, timeline or tick_ms')
    by_id={}; seen=set()
    for n in nodes:
        if not isinstance(n,dict) or not isinstance(n.get('id'),str) or not n['id'] or len(n['id'])>64 or not isinstance(n.get('mac'),str):
            raise ValueError('invalid script node')
        mac=n['mac'].lower()
        if not MAC.fullmatch(mac) or n['id'] in by_id or mac in seen:
            raise ValueError('duplicate or invalid script identity')
        by_id[n['id']]=mac; seen.add(mac)
    active=set(); previous=-1; compiled=[]; traffic=[{'from':'A','to':'B'}]
    for step in steps:
        if not isinstance(step,dict): raise ValueError('invalid timeline entry')
        at=step.get('at_s')
        if type(at) not in (int,float) or not math.isfinite(at) or at<0 or at>3600 or at<=previous:
            raise ValueError('timeline times must increase within 0..3600 seconds')
        previous=at
        links=step.get('links')
        if not isinstance(links,list) or len(links)>496: raise ValueError('each phase requires complete links')
        normalized=[]; pairs=set()
        for link in links:
            if not isinstance(link,list) or not 3<=len(link)<=5 or link[0] not in by_id or link[1] not in by_id or link[0]==link[1] or type(link[2]) is not bool:
                raise ValueError('invalid link')
            if len(link)>=4 and (type(link[3]) not in (int,float) or not math.isfinite(link[3])):
                raise ValueError('invalid expected RSSI')
            direction=link[4] if len(link)==5 else '<>'
            if direction not in ('<>','both'):
                raise ValueError('unidirectional links are unsupported on these boards')
            pair=tuple(sorted(link[:2]))
            if pair in pairs: raise ValueError('duplicate link')
            pairs.add(pair); normalized.append((link[0],link[1],link[2]))
            if link[2]: active.update(link[:2])
        if 'traffic' in step:
            traffic=step['traffic'] if isinstance(step['traffic'],list) else [step['traffic']]
        if not isinstance(traffic,list) or len(traffic)>8: raise ValueError('invalid traffic')
        flows=[]
        for flow in traffic:
            if not isinstance(flow,dict) or flow.get('from') not in by_id or flow.get('to') not in by_id or flow['from']==flow['to']:
                raise ValueError('invalid traffic endpoints')
            active.update((flow['from'],flow['to'])); flows.append((flow['from'],flow['to']))
        compiled.append({'at_s':float(at),'links':normalized,'traffic':flows})
    if compiled[0]['at_s']!=0: raise ValueError('first phase must start at zero')
    if not active: raise ValueError('script has no participating nodes')
    if any(by_id[n] not in configured for n in active): raise ValueError('participating node missing from local mapping')
    # Bound sequential SSH calls so leases can be renewed even on timeouts.
    if len(active)>5: raise ValueError('mobility supports at most five active nodes')
    active_macs={n:by_id[n] for n in by_id if n in active}
    for step in compiled:
        allowed={mac:[] for mac in active_macs.values()}
        for a,b,up in step['links']:
            if up and a in active_macs and b in active_macs:
                allowed[by_id[a]].append(by_id[b]); allowed[by_id[b]].append(by_id[a])
        if any(len(v)>8 for v in allowed.values()): raise ValueError('filter peer capacity exceeded')
        step['allow']={k:sorted(v) for k,v in allowed.items()}
    return {'name':str(script.get('name') or 'mobility')[:120], 'tick_ms':tick,
            'nodes':active_macs,'steps':compiled,'duration_s':previous+30}


REQUEST_ID=re.compile(r'^[A-Za-z0-9_-]{8,64}$')


def prepare_multiflow(body, configured, max_payload):
    fields={'mode','request_id','bindings','payload_hex','interval_ms','phase_wait_ms','active_duration_ms'}
    if not isinstance(body,dict) or set(body)!=fields or body.get('mode')!='multi_flow_v1':
        raise ValueError('invalid multi-flow request fields')
    bindings=body['bindings']
    if not isinstance(bindings,dict) or set(bindings)!={'A','B','C','D'}:
        raise ValueError('four bindings A B C D required')
    if any(not isinstance(v,str) or not MAC.fullmatch(v.lower()) for v in bindings.values()):
        raise ValueError('invalid binding')
    bindings={k:v.lower() for k,v in bindings.items()}
    if len(set(bindings.values()))!=4 or any(v not in configured for v in bindings.values()):
        raise ValueError('four distinct configured nodes required')
    for key,low,high in (('interval_ms',1000,60000),('phase_wait_ms',1000,300000),('active_duration_ms',5000,600000)):
        if type(body[key]) is not int or not low<=body[key]<=high: raise ValueError(key+' outside allowed range')
    raw_hex=body['payload_hex']; rid=body['request_id']
    if not isinstance(rid,str) or not REQUEST_ID.fullmatch(rid): raise ValueError('invalid request_id')
    if not isinstance(raw_hex,str) or not raw_hex or len(raw_hex)%2 or not re.fullmatch(r'[0-9a-fA-F]+',raw_hex): raise ValueError('invalid payload_hex')
    raw=bytes.fromhex(raw_hex)
    if len(raw)>max_payload: raise ValueError('payload exceeds configured limit')
    traffic=[{'from':'A','to':'B'},{'from':'C','to':'D'}]
    script={'name':'four-node two-flow','tick_ms':body['interval_ms'],
            'nodes':[{'id':k,'mac':v} for k,v in bindings.items()],
            'timeline':[{'at_s':0,'links':[['A','B',True],['C','D',True]],'traffic':traffic},
                        {'at_s':body['phase_wait_ms']/1000,'links':[['A','C',True],['C','B',True],['C','D',True],['A','B',False]],'traffic':traffic}]}
    plan=compile_script(script,configured)
    plan['duration_s']=(body['phase_wait_ms']+body['active_duration_ms'])/1000
    canonical={**body,'bindings':bindings,'payload_hex':raw.hex()}
    fingerprint=hashlib.sha256(json.dumps(canonical,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    flows=[{'flow_id':'flow_1','origin':bindings['A'],'dst':bindings['B']},
           {'flow_id':'flow_2','origin':bindings['C'],'dst':bindings['D']}]
    task=dict(request_id=rid,fingerprint=fingerprint,origin=bindings['A'],dst=bindings['B'],payload_hex=raw.hex(),
              payload_sha256=hashlib.sha256(raw).hexdigest(),mode='multi_flow_v1',expected_path=None,
              interval_ms=body['interval_ms'],scenario='multi_flow_four',relay=None,flows=flows,
              phase_wait_ms=body['phase_wait_ms'],active_duration_ms=body['active_duration_ms'])
    return plan,task


def prepare_user_plan(body, configured, max_payload):
    """Validate a manual one-shot or periodic user script before device operations."""
    if not isinstance(body,dict): raise ValueError('task must be an object')
    mode=body.get('mode'); arrival_end_s=None
    fields={'mode','path','payload_hex','request_id'} if mode=='manual' else {'mode','script','origin','dst','payload_hex','request_id'} if mode=='script' else None
    optional={'interval_ms','scenario','relay','phase_wait_ms','active_duration_ms'} if mode=='script' else set()
    if fields is None or not fields<=set(body) or set(body)-fields-optional: raise ValueError('invalid task fields or mode')
    if mode=='script' and 'interval_ms' not in body: raise ValueError('periodic script requires explicit interval_ms')
    interval_ms=body['interval_ms'] if mode=='script' else None
    if mode=='script' and (type(interval_ms) is not int or not 1000<=interval_ms<=60000): raise ValueError('interval_ms must be an integer from 1000 to 60000')
    rid=body['request_id']; raw_hex=body['payload_hex']
    if not isinstance(rid,str) or not REQUEST_ID.fullmatch(rid): raise ValueError('invalid request_id')
    if not isinstance(raw_hex,str) or not raw_hex or len(raw_hex)%2 or not re.fullmatch(r'[0-9a-fA-F]+',raw_hex): raise ValueError('payload_hex must contain non-empty complete bytes')
    raw=bytes.fromhex(raw_hex)
    if len(raw)>max_payload: raise ValueError('payload exceeds configured limit')
    if mode=='manual':
        path=body['path']
        if not isinstance(path,list) or not 2<=len(path)<=5 or any(not isinstance(x,str) or not MAC.fullmatch(x.lower()) for x in path): raise ValueError('path must contain 2..5 canonical MACs')
        path=[x.lower() for x in path]
        if len(set(path))!=len(path) or any(x not in configured for x in path): raise ValueError('path nodes must be distinct and configured')
        ids=['p'+str(i+1) for i in range(len(path))]
        script={'name':'manual expected path','tick_ms':1000,'nodes':[{'id':n,'mac':m} for n,m in zip(ids,path)],
                'timeline':[{'at_s':0,'links':[[ids[i],ids[i+1],True] for i in range(len(ids)-1)],'traffic':{'from':ids[0],'to':ids[-1]}}]}
        origin,dst=path[0],path[-1]
    else:
        origin,dst=body['origin'],body['dst']
        if (not isinstance(origin,str) or not MAC.fullmatch(origin.lower()) or not isinstance(dst,str) or not MAC.fullmatch(dst.lower()) or origin.lower()==dst.lower()): raise ValueError('invalid source or destination')
        origin,dst=origin.lower(),dst.lower(); path=None
        script=copy.deepcopy(body['script'])
        scenario=body.get('scenario')
        if scenario!='relay_arrival' and ('phase_wait_ms' in body or 'active_duration_ms' in body): raise ValueError('timing controls require relay_arrival')
        for key,low,high in (('phase_wait_ms',1000,300000),('active_duration_ms',5000,600000)):
            if key in body and (type(body[key]) is not int or not low<=body[key]<=high): raise ValueError(key+' outside allowed range')
        if scenario is not None and scenario not in ('shortcut','relay_arrival','relay_handover','multi_flow'): raise ValueError('invalid scenario')
        if scenario not in ('shortcut','relay_arrival') and 'relay' in body: raise ValueError('relay only applies to shortcut or relay_arrival')
        if isinstance(script,dict) and str(script.get('name','')).startswith('③') and scenario!='shortcut': raise ValueError('shortcut requires explicit scenario and relay')
        if isinstance(script,dict) and str(script.get('name','')).startswith('①') and scenario!='relay_arrival': raise ValueError('relay_arrival requires explicit scenario and relay')
        if scenario=='shortcut':
            relay=body.get('relay')
            if not isinstance(relay,str) or not MAC.fullmatch(relay.lower()): raise ValueError('shortcut requires configured relay')
            relay=relay.lower()
            if relay in (origin,dst) or relay not in configured: raise ValueError('shortcut relay must be distinct and configured')
            timeline=script.get('timeline') if isinstance(script,dict) else None
            if not isinstance(timeline,list) or len(timeline)!=2 or not all(isinstance(x,dict) for x in timeline): raise ValueError('shortcut requires two phases')
            script={'name':'shortcut user-selected endpoints and relay','tick_ms':1000,
                    'nodes':[{'id':'src','mac':origin},{'id':'relay','mac':relay},{'id':'dst','mac':dst}],
                    'timeline':[{'at_s':timeline[0].get('at_s'),'links':[['src','relay',True],['relay','dst',True],['src','dst',False]]},
                                {'at_s':timeline[1].get('at_s'),'links':[['src','relay',True],['relay','dst',True],['src','dst',True]]}]}
        if scenario=='relay_arrival':
            relay=body.get('relay')
            if not isinstance(relay,str) or not MAC.fullmatch(relay.lower()): raise ValueError('relay_arrival requires configured relay')
            relay=relay.lower()
            if relay in (origin,dst) or relay not in configured: raise ValueError('relay_arrival relay must be distinct and configured')
            timeline=script.get('timeline') if isinstance(script,dict) else None
            if not isinstance(timeline,list) or not 2<=len(timeline)<=3 or not all(isinstance(x,dict) for x in timeline): raise ValueError('relay_arrival requires two or three timing entries')
            times=[entry.get('at_s') for entry in timeline]
            if any(type(t) not in (int,float) or not math.isfinite(t) or not 0<=t<=3600 for t in times) or times[0]!=0 or any(b<=a for a,b in zip(times,times[1:])):
                raise ValueError('invalid relay_arrival timing')
            if 'phase_wait_ms' in body:
                shift=body['phase_wait_ms']/1000-times[1]
                times=[times[0]]+[t+shift for t in times[1:]]
                if times[-1]>3600: raise ValueError('invalid relay_arrival timing')
            arrival_end_s=times[-1]
            script={'name':'relay arrival user-selected endpoints and relay','tick_ms':1000,
                    'nodes':[{'id':'src','mac':origin},{'id':'relay','mac':relay},{'id':'dst','mac':dst}],
                    'timeline':[{'at_s':times[0],'links':[['src','relay',False],['relay','dst',False],['src','dst',False]]},
                                {'at_s':times[1],'links':[['src','relay',True],['relay','dst',True],['src','dst',False]]}]}
        if not isinstance(script,dict) or not isinstance(script.get('nodes'),list) or not isinstance(script.get('timeline'),list): raise ValueError('invalid script')
        by_mac={n['mac'].lower():n['id'] for n in script['nodes'] if isinstance(n,dict) and isinstance(n.get('mac'),str) and isinstance(n.get('id'),str)}
        if origin not in by_mac or dst not in by_mac: raise ValueError('source and destination must be script nodes')
        for phase in script['timeline']:
            if not isinstance(phase,dict): raise ValueError('invalid timeline entry')
            phase['traffic']={'from':by_mac[origin],'to':by_mac[dst]}
    plan=compile_script(script,configured)
    if mode=='manual': plan['duration_s']=MANUAL_LIMIT_S
    else:
        plan['tick_ms']=interval_ms
        if arrival_end_s is not None:
            plan['duration_s']=(plan['steps'][1]['at_s']+body['active_duration_ms']/1000 if 'active_duration_ms' in body else arrival_end_s+30)
    canonical=dict(mode=mode,script=script,origin=origin,dst=dst,payload_hex=raw.hex(),request_id=rid,path=path)
    if mode=='script':
        canonical.update(interval_ms=interval_ms,scenario=body.get('scenario'),relay=body.get('relay','').lower())
        if arrival_end_s is not None:
            canonical['arrival_end_s']=arrival_end_s
            for key in ('phase_wait_ms','active_duration_ms'):
                if key in body: canonical[key]=body[key]
    fingerprint=hashlib.sha256(json.dumps(canonical,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    task={'request_id':rid,'fingerprint':fingerprint,'origin':origin,'dst':dst,'payload_hex':raw.hex(),
          'payload_sha256':hashlib.sha256(raw).hexdigest(),'mode':mode,'expected_path':path,'interval_ms':interval_ms,'scenario':body.get('scenario') if mode=='script' else None,'relay':body.get('relay','').lower() if mode=='script' else None}
    if arrival_end_s is not None:
        task['phase_wait_ms']=int(plan['steps'][1]['at_s']*1000)
        task['active_duration_ms']=int((plan['duration_s']-plan['steps'][1]['at_s'])*1000)
        task['phase_wait_override_ms']=body.get('phase_wait_ms')
        task['active_duration_override_ms']=body.get('active_duration_ms')
    return plan,task


class MobilityRunner:
    def __init__(self, injector, store, *, lease_adapter=None):
        self.injector=injector; self.store=store; self.lease_adapter=lease_adapter or TailnetFilterLease()
        self.lock=threading.RLock(); self.stop_event=threading.Event(); self.thread=None
        self.data={'state':'idle','error':None,'run_id':None,'script_name':None,'phase_index':None,
                   'phase_at_s':None,'phase_state':'unapplied','target_phase_index':None,'elapsed_ms':0,'nodes':[],'events':[],'restoration':'not_required',
                   'completion_reason':None,'started_at_ms':None,'finished_at_ms':None}
        self.started=None; self.plan_started=None; self.plan_stopped=None; self.plan_duration_ms=None
        self.evidence=None; self.evidence_runs=[]; self.destination_event=threading.Event()
        init_schema(store)
    def status(self):
        with self.lock:
            out=copy.deepcopy(self.data)
            out['mobility_protocol']='network.mobility.v2'
            out['capabilities']={'progress_v1':True,'relay_arrival_timing':True,'user_script_periodic':True,'shortcut_rebind':True,'relay_arrival_rebind':True,'relay_arrival_defer_unroutable':True,'packet_phase_identity':True,'cache_gap_diagnostic':True,'multi_flow_v1':MULTIFLOW_REMOTE_SAFE}
            now=time.monotonic()
            if self.started is not None and out['state'] in ('running','stopping'):
                out['elapsed_ms']=int((now-self.started)*1000)
            progress=copy.deepcopy(self.data.get('progress',{'stage':'idle','stage_started_ms':None,'wait_reason':None}))
            progress['plan_duration_ms']=self.plan_duration_ms
            progress['plan_elapsed_ms']=None
            progress['plan_remaining_ms']=None
            if self.plan_started is not None and self.plan_duration_ms is not None:
                end=self.plan_stopped if self.plan_stopped is not None else now
                elapsed=max(0,int((end-self.plan_started)*1000))
                progress['plan_elapsed_ms']=min(self.plan_duration_ms,elapsed)
                if self.plan_stopped is None and out['state']=='running':
                    progress['plan_remaining_ms']=max(0,self.plan_duration_ms-elapsed)
            out['progress']=progress
            return out
    def _progress(self,stage,wait_reason=None,*,force=False):
        with self.lock:
            if not force and (self.stop_event.is_set() or self.data.get('state')!='running'): return
            previous=self.data.get('progress',{})
            if previous.get('stage')==stage and previous.get('wait_reason')==wait_reason: return
            self.data['progress']={'stage':stage,'wait_reason':wait_reason,
                                   'stage_started_ms':int((time.monotonic()-self.started)*1000) if self.started is not None else None}
    def event(self,kind,**fields):
        with self.lock:
            self.data['events'].append({'kind':kind,'at_ms':int((time.monotonic()-self.started)*1000) if self.started else 0,**fields})
            self.data['events']=self.data['events'][-200:]
    def _evidence_event(self,run,kind,**fields):
        with self.lock:
            if self.data.get('run_id')==run:
                self.event(kind,**fields)
                if kind=='destination_received': self.destination_event.set()
    def evidence_history(self,run):
        if not isinstance(run,str) or len(run)!=32 or any(c not in '0123456789abcdef' for c in run): raise ValueError('invalid run id')
        return history(self.store,run)
    def start(self,script):
        config=self.injector.config()
        if config['transport']!='tailscale': raise ValueError('mobility requires tailscale transport')
        client=self.injector.tailnet_factory(config['tailnet_config'])
        return self._start(compile_script(script,client.nodes),client,None)
    def start_request(self,body):
        if isinstance(body,dict) and set(body)=={'script'}: return self.start(body['script'])
        if isinstance(body,dict) and body.get('mode')=='multi_flow_v1' and not MULTIFLOW_REMOTE_SAFE:
            raise ValueError('multi-flow unavailable: remote lease and phase bound send unsupported')
        config=self.injector.config()
        if config['transport']!='tailscale': raise ValueError('mobility requires tailscale transport')
        client=self.injector.tailnet_factory(config['tailnet_config'])
        plan,task=(prepare_multiflow(body,client.nodes,config['max_payload_bytes']) if isinstance(body,dict) and body.get('mode')=='multi_flow_v1' else prepare_user_plan(body,client.nodes,config['max_payload_bytes']))
        return self._start(plan,client,task)
    def _start(self,plan,client,task):
        with self.lock:
            if task:
                with self.store.lock:
                    previous=self.store.db.execute('SELECT fingerprint,run_id,state,error,restoration FROM mobility_user_requests WHERE request_id=?',(task['request_id'],)).fetchone()
                if previous:
                    if previous[0]!=task['fingerprint']: raise ValueError('request_id already belongs to another task')
                    if self.data.get('run_id')==previous[1]:
                        result=self.status(); result['replayed']=True; return result
                    return dict(run_id=previous[1],state=previous[2] if previous[2] in ('completed','failed') else 'unknown',
                                error=previous[3] or ('previous run outcome unknown; no retry' if previous[2]=='reserved' else None),
                                restoration=previous[4],user_request_id=task['request_id'],replayed=True,
                                mode=task['mode'],send_policy='once' if task['mode']=='manual' else 'periodic',interval_ms=task['interval_ms'],scenario=task['scenario'],relay=task['relay'],expected_path=task['expected_path'],
                                path_semantics='allowed_adjacent_pairs_not_forced' if task['mode']=='manual' else 'script_defined_allowed_links_not_forced',
                                payload_sha256=task['payload_sha256'],phase_wait_ms=task.get('phase_wait_ms'),active_duration_ms=task.get('active_duration_ms'),flows=copy.deepcopy(task.get('flows',[])))
            if self.data['state'] in ('running','stopping'): raise ValueError('mobility already running')
            run=uuid.uuid4().hex
            self.injector.reserve_mobility(run)
            try:
                if task:
                    claim,_=self.store.claim_injection(task['request_id'],task['origin'],task['dst'],task['payload_sha256'],len(bytes.fromhex(task['payload_hex'])))
                    if claim!='claimed': raise ValueError('request_id already reserved; no retry')
                    with self.store.lock:
                        self.store.db.execute('INSERT INTO mobility_user_requests VALUES(?,?,?,?,?,?)',
                            (task['request_id'],task['fingerprint'],run,'reserved',None,'not_required'))
                        self.store.db.commit()
            except Exception:
                self.injector.release_mobility(run); raise
            if self.evidence is not None: self.evidence.cancel()
            self.stop_event.clear(); self.destination_event=threading.Event(); self.started=time.monotonic()
            self.plan_started=None; self.plan_stopped=None
            self.plan_duration_ms=int(plan['duration_s']*1000) if not task or task['mode']=='script' else None
            self.data={'state':'running','error':None,'run_id':run,'script_name':plan['name'],
                       'phase_index':None,'phase_at_s':None,'phase_state':'unapplied','target_phase_index':None,'elapsed_ms':0,
                       'nodes':[{'id':n,'mac':m,'state':'preflight'} for n,m in plan['nodes'].items()],
                       'events':[],'restoration':'not_required','completion_reason':None,
                       'started_at_ms':int(time.time()*1000),'finished_at_ms':None}
            self._progress('preparing')
            if task:
                self.data.update(mode=task['mode'],user_request_id=task['request_id'],send_policy='once' if task['mode']=='manual' else 'periodic',interval_ms=task['interval_ms'],scenario=task['scenario'],relay=task['relay'],
                                 expected_path=task['expected_path'],
                                 path_semantics='allowed_adjacent_pairs_not_forced' if task['mode']=='manual' else 'script_defined_allowed_links_not_forced',
                                 payload_sha256=task['payload_sha256'],phase_wait_ms=task.get('phase_wait_ms'),active_duration_ms=task.get('active_duration_ms'))
                if task.get('flows'): self.data['flows']=copy.deepcopy(task['flows'])
            self.thread=threading.Thread(target=self._run,args=(run,plan,client,task),daemon=True,name='real-mobility')
            self.thread.start()
            return self.status()
    def stop(self):
        with self.lock:
            if self.data['state']=='running':
                self.data.update(state='stopping',phase_state='stopping',target_phase_index=None,phase_index=None,phase_at_s=None)
                if self.data['restoration'] in ('armed','transitioning'): self.data['restoration']='restoring'
                self.stop_event.set()
                self._progress('stopping',force=True)
            return self.status()
    def close(self):
        self.stop()
        if self.thread: self.thread.join()
        for evidence in self.evidence_runs: evidence.close()
    def _run(self,run,plan,client,task=None):
        armed=[]; failure=None; cursors={}; cursor_exact={}; boots={}; observer_floors={}; tracked=collections.deque(maxlen=512); allow_now={}; last_lease={}
        fast_script=task is None or task.get('mode') in ('script','multi_flow_v1')
        attempted=False; user_sent=False; manual_done_at=None; packet_index=0; uncertain_writes=set()
        try:
            preflight_cancel=threading.Event()
            class PreflightStop:
                def is_set(inner): return self.stop_event.is_set() or preflight_cancel.is_set()
            preflight_stop=PreflightStop()
            def check_node(mac):
                if preflight_stop.is_set(): return None
                try:
                    info=client.call(mac,'info',{},uuid.uuid4().hex)
                    if preflight_stop.is_set(): return None
                    if (info.get('ok') is not True or info.get('link_filter_enabled') is not False or
                            info.get('mode') != 'active' or info.get('radio') is not True or
                            info.get('stopping') is True or info.get('locked_until_reset') is True or
                            info.get('link_mode_active') != 'espnow' or
                            type(info.get('boot_id')) is not int or not 1<=info['boot_id']<=0xffffffff):
                        raise ValueError('node filter baseline is enabled or unverified')
                    self.lease_adapter.preflight(info)
                    boot=info['boot_id']
                    self.event('preflight_info_ready',observer=mac)
                    if fast_script:
                        # No cursor traversal is needed for exact cached_find. A
                        # same-board clock floor rejects records older than this run.
                        stamp=info.get('monotonic_ms')
                        floor=stamp if type(stamp) is int and 0<=stamp<=9007199254740991 else None
                        with self.lock:
                            next(n for n in self.data['nodes'] if n['mac']==mac)['state']='ready'
                        self.event('observation_baseline',observer=mac,method='observer_monotonic' if floor is not None else 'unavailable',coverage_state='unknown')
                        return boot,None,None,floor
                    with self.lock:
                        next(n for n in self.data['nodes'] if n['mac']==mac)['state']='sampling_records'
                    cursor_diagnostics={}
                    baseline=receipt_cursor(client,mac,stop_event=preflight_stop,diagnostics=cursor_diagnostics)
                    if preflight_stop.is_set(): return None
                    if baseline is None or baseline['boot_id'] != boot:
                        if baseline is not None: cursor_diagnostics.update(reason='board_boot_mismatch',stage='field_records')
                        self.event('record_cursor_unavailable',observer=mac,**cursor_diagnostics)
                        raise ValueError('record cursor unavailable: '+str(cursor_diagnostics.get('reason') or 'unknown'))
                    with self.lock:
                        next(n for n in self.data['nodes'] if n['mac']==mac)['state']='ready'
                    self.event('record_cursor_ready',observer=mac,method=baseline['method'],exact=baseline['exact'])
                    if not baseline['exact']: self.event('record_cursor_approximate',observer=mac,cursor=baseline['cursor'])
                    return boot,baseline['cursor'],baseline['exact'],None
                except Exception as exc:
                    preflight_cancel.set()
                    self.event('preflight_failed',observer=mac,reason=str(exc)[:160])
                    raise
            # One read-only worker per board; commands for the same Pi remain sequential.
            with concurrent.futures.ThreadPoolExecutor(max_workers=len(plan['nodes']),thread_name_prefix='mobility-preflight') as pool:
                futures={pool.submit(check_node,mac):mac for mac in plan['nodes'].values()}
                for future in concurrent.futures.as_completed(futures):
                    result=future.result()
                    if result is not None:
                        mac=futures[future]; boots[mac],cursors[mac],cursor_exact[mac],observer_floors[mac]=result
            if self.stop_event.is_set(): return
            if len(boots)!=len(plan['nodes']): raise ValueError('preflight incomplete')
            self.event('preflight_passed',nodes=len(boots),observation_baseline='observer_monotonic' if fast_script else 'record_cursor')
            evidence=MobilityEvidence(self.store,client,run,boots,self._evidence_event,baseline_cursors={} if fast_script else {mac:{'cursor':value,'exact':cursor_exact[mac]} for mac,value in cursors.items()},observer_time_floors=observer_floors if fast_script else None)
            with self.lock:
                self.evidence=evidence; self.evidence_runs=[x for x in self.evidence_runs if any(t.is_alive() for t in x.threads)]; self.evidence_runs.append(evidence)
            start=time.monotonic(); tick_anchor=start; phase=-1; tick=0; phase_sent={}; phase_empty_reason=None
            with self.lock: self.plan_started=start
            def refresh_if_due():
                # Leave enough time for each bounded SSH call and final cleanup.
                threshold=renewal_delay(len(armed))
                if armed and time.monotonic()-min(last_lease.values())>=threshold:
                    with self.lock: previous=dict(self.data.get('progress',{}))
                    self._progress('configuring')
                    try:
                        for node in list(armed):
                            if self.stop_event.is_set(): return
                            issued=time.monotonic()
                            self.lease_adapter.apply(client,node,run,allow_now[node])
                            last_lease[node]=issued
                    finally:
                        if previous.get('stage'): self._progress(previous['stage'],previous.get('wait_reason'))
            while not self.stop_event.is_set():
                elapsed=time.monotonic()-start
                if manual_done_at is not None and self.destination_event.is_set():
                    self.event('manual_hold_complete',reason='destination_received'); break
                if manual_done_at is not None and time.monotonic()>=manual_done_at:
                    self.event('manual_hold_complete',reason='hold_timeout'); break
                if elapsed>=plan['duration_s']:
                    if task and task['mode']=='manual' and not attempted: failure='task expired before send'
                    break
                if manual_done_at is not None:
                    self._progress('waiting','manual_hold')
                    refresh_if_due()
                    self.stop_event.wait(max(0,min(.2,manual_done_at-time.monotonic())))
                    continue
                due=max(i for i,s in enumerate(plan['steps']) if s['at_s']<=elapsed)
                if due!=phase:
                    if task and task['mode'] in ('script','multi_flow_v1'):
                        if phase>=0 and not phase_sent.get(phase): self.event('phase_no_submission',phase=phase,reason='expected_wait_for_relay' if task.get('scenario')=='relay_arrival' and phase==0 else 'phase_elapsed_or_blocked')
                        for skipped in range(phase+1,due): self.event('phase_skipped',phase=skipped,reason='phase_elapsed_before_application')
                    step=plan['steps'][due]
                    with self.lock:
                        if self.stop_event.is_set(): break
                        self._progress('configuring')
                        self.data.update(phase_state='transitioning',target_phase_index=due,phase_index=None,phase_at_s=None,restoration='transitioning')
                        self.event('phase_transitioning',target_phase_index=due,expected_only=True)
                    refresh_if_due()
                    if self.stop_event.is_set(): break
                    phase_errors=[]
                    def apply_node(mac,allow):
                        if self.stop_event.is_set(): return False
                        began=time.monotonic()
                        try:
                            self.lease_adapter.apply(client,mac,run,allow)
                        except Exception:
                            self.event('phase_write_completed',observer=mac,phase=due,duration_ms=int((time.monotonic()-began)*1000),outcome='unknown')
                            raise
                        self.event('phase_write_completed',observer=mac,phase=due,duration_ms=int((time.monotonic()-began)*1000),outcome='confirmed')
                        return True
                    # Reserve restoration before dispatch: a failed or lost reply may have applied.
                    # Wait for every started write before any cleanup; a late write must not outlive restoration.
                    with concurrent.futures.ThreadPoolExecutor(max_workers=len(step['allow']),thread_name_prefix='mobility-filter') as pool:
                        pending={}
                        for mac,allow in step['allow'].items():
                            if self.stop_event.is_set(): break
                            issued=time.monotonic()
                            if mac not in armed:
                                armed.append(mac); allow_now[mac]=allow; last_lease[mac]=issued
                            pending[pool.submit(apply_node,mac,allow)]=(mac,allow,issued)
                        for future in concurrent.futures.as_completed(pending):
                            mac,allow,issued=pending[future]
                            try:
                                if future.result():
                                    allow_now[mac]=allow; last_lease[mac]=issued
                                    with self.lock: next(n for n in self.data['nodes'] if n['mac']==mac)['state']='filtered'
                            except Exception as exc:
                                uncertain_writes.add(mac)
                                phase_errors.append((mac,exc)); self.event('phase_write_failed',observer=mac,reason=str(exc)[:160],outcome='unknown')
                    if phase_errors: raise phase_errors[0][1]
                    if self.stop_event.is_set(): break
                    phase=due; phase_empty_reason=None
                    with self.lock:
                        if self.stop_event.is_set(): break
                        # Explicit user durations start only after the corresponding
                        # configuration is confirmed; legacy time axes stay unchanged.
                        if task and task.get('scenario')=='relay_arrival':
                            applied_elapsed=time.monotonic()-start
                            if phase==0 and task.get('phase_wait_override_ms') is not None:
                                adjusted=applied_elapsed+task['phase_wait_override_ms']/1000
                                shift=adjusted-plan['steps'][1]['at_s']
                                plan['steps'][1]['at_s']=adjusted
                                plan['duration_s']+=shift
                            if phase==1 and task.get('active_duration_override_ms') is not None:
                                plan['duration_s']=applied_elapsed+task['active_duration_override_ms']/1000
                            self.plan_duration_ms=int(plan['duration_s']*1000)
                        if task and task['mode']=='multi_flow_v1':
                            applied_elapsed=time.monotonic()-start
                            if phase==0:
                                plan['steps'][1]['at_s']=applied_elapsed+task['phase_wait_ms']/1000
                                plan['duration_s']=plan['steps'][1]['at_s']+task['active_duration_ms']/1000
                            else:
                                plan['duration_s']=applied_elapsed+task['active_duration_ms']/1000
                            self.plan_duration_ms=int(plan['duration_s']*1000)
                            tick_anchor=time.monotonic(); tick=0
                        self.data.update(phase_index=phase,phase_at_s=step['at_s'],phase_state='applied',target_phase_index=None,restoration='armed')
                        self.event('phase_applied',phase=phase,expected_only=True,expected_allow=copy.deepcopy(step['allow']))
                        # The relay is now permitted: start a fresh cadence immediately.
                        # Previous deferred slots are never replayed.
                        if task and task.get('scenario')=='relay_arrival' and phase==1:
                            tick_anchor=time.monotonic(); tick=0
                    if task and task['mode']=='manual' and not attempted:
                        self._progress('waiting','settling')
                        refresh_if_due(); self.event('settling',duration_ms=int(MANUAL_SETTLE_S*1000))
                        if self.stop_event.wait(MANUAL_SETTLE_S): break
                if task and task.get('scenario')=='relay_arrival' and phase==0:
                    self._progress('waiting','waiting_for_expected_relay')
                    if time.monotonic()-tick_anchor >= tick*plan['tick_ms']/1000:
                        self.event('packet_deferred',phase_index=phase,reason='waiting_for_expected_relay',expected_only=True)
                        tick=max(tick+1,int((time.monotonic()-tick_anchor)*1000//plan['tick_ms'])+1)
                    refresh_if_due()
                    waits=[tick_anchor+tick*plan['tick_ms']/1000-time.monotonic(),start+plan['duration_s']-time.monotonic()]
                    if phase+1<len(plan['steps']): waits.append(start+plan['steps'][phase+1]['at_s']-time.monotonic())
                    if armed: waits.append(min(last_lease.values())+renewal_delay(len(armed))-time.monotonic())
                    self.stop_event.wait(max(.01,min(waits)))
                    continue
                if time.monotonic()-tick_anchor >= tick*plan['tick_ms']/1000:
                    # A reboot can clear an empty allow-list: verify lease/boot before traffic.
                    refresh_if_due()
                    if self.stop_event.is_set(): break
                    if task and task['mode'] in ('script','multi_flow_v1') and time.monotonic()-start>=plan['duration_s']:
                        phase_empty_reason='duration_elapsed_before_verification'
                        self.event('schedule_finished',reason='duration_elapsed'); break
                    self._progress('verifying')
                    verification_began=time.monotonic()
                    def verify_node(node):
                        if self.stop_event.is_set(): return None
                        started=time.monotonic()
                        current=client.call(node,'info',{},uuid.uuid4().hex)
                        caps=current.get('tailnet_control')
                        if (current.get('boot_id')!=boots[node] or current.get('link_filter_enabled') is not True or
                                current.get('mode')!='active' or current.get('radio') is not True or
                                current.get('link_mode_active')!='espnow' or current.get('stopping') is True or
                                not isinstance(caps,dict) or caps.get('lease_state')!='active' or caps.get('lease_id')!=run):
                            raise ValueError('node restarted or filter lease no longer active')
                        return started
                    with concurrent.futures.ThreadPoolExecutor(max_workers=len(armed),thread_name_prefix='mobility-verify') as pool:
                        checks={pool.submit(verify_node,node):node for node in armed}
                        verified=[]; verify_errors=[]
                        for future in concurrent.futures.as_completed(checks):
                            try:
                                result=future.result()
                                if result is not None: verified.append(result)
                            except Exception as exc:
                                verify_errors.append(exc); self.event('pre_send_verify_failed',observer=checks[future],reason=str(exc)[:160])
                    if verify_errors: raise verify_errors[0]
                    if self.stop_event.is_set(): break
                    if task and task['mode'] in ('script','multi_flow_v1') and time.monotonic()-start>=plan['duration_s']:
                        phase_empty_reason='pre_send_verification_exceeded_duration'
                        self.event('schedule_finished',reason='duration_elapsed'); break
                    if len(verified)!=len(armed) or time.monotonic()-min(verified)>SSH_BOUND_S:
                        raise ValueError('pre-send verification expired; no send')
                    self.event('pre_send_verified',nodes=len(verified),duration_ms=int((time.monotonic()-verification_began)*1000),oldest_check_age_ms=int((time.monotonic()-min(verified))*1000))
                    if task and task['mode']=='multi_flow_v1':
                        deadline=min(start+plan['duration_s'],start+plan['steps'][phase+1]['at_s']) if phase+1<len(plan['steps']) else start+plan['duration_s']
                        jobs=[]
                        for flow in task['flows']:
                            if self.stop_event.is_set() or time.monotonic()>=deadline: break
                            packet_index+=1
                            rid=task['request_id'] if packet_index==1 else 'mob_'+run+'_'+str(packet_index)
                            raw=bytes.fromhex(task['payload_hex'])
                            if packet_index>1:
                                claim,_=self.store.claim_injection(rid,flow['origin'],flow['dst'],task['payload_sha256'],len(raw))
                                if claim!='claimed': raise ValueError('packet request already reserved')
                            record_attempt(self.store,run,flow,rid,packet_index,phase)
                            jobs.append((dict(flow),rid,packet_index))
                        def send_flow(job):
                            flow,rid,index=job
                            dispatched=[False]
                            def on_dispatch():
                                update_attempt(self.store,run,rid,int((time.monotonic()-self.started)*1000),'dispatching')
                                dispatched[0]=True
                                self.event('send_started',flow_id=flow['flow_id'],request_id=rid,packet_index=index,phase_index=phase,origin=flow['origin'],dst=flow['dst'])
                            try:
                                result=self.injector.send(flow['origin'],flow['dst'],task['payload_hex'],rid,_owner=run,_cancel_event=self.stop_event,_deadline=deadline,_parallel=True,_on_dispatch=on_dispatch)
                            except Exception:
                                if dispatched[0]: self.event('send_finished',flow_id=flow['flow_id'],request_id=rid,packet_index=index,phase_index=phase,outcome='unknown')
                                raise
                            self.event('send_finished',flow_id=flow['flow_id'],request_id=rid,packet_index=index,phase_index=phase,outcome='accepted')
                            return result
                        failures=[]
                        if jobs:
                            attempted=True
                            self._progress('sending')
                            # Wait for all dispatched calls before any phase write or restore.
                            with concurrent.futures.ThreadPoolExecutor(max_workers=2,thread_name_prefix='mobility-flow') as pool:
                                pending={pool.submit(send_flow,job):job for job in jobs}
                                for future in concurrent.futures.as_completed(pending):
                                    flow,rid,index=pending[future]
                                    committed=False
                                    try:
                                        result=future.result()
                                        self.store.finish_injection(rid,result=result)
                                        committed=True
                                        update_attempt(self.store,run,rid,int((time.monotonic()-self.started)*1000),'accepted')
                                        if result['origin_boot'] != boots[flow['origin']]: raise ValueError('source board restarted after preflight; send outcome recorded')
                                        item={'request_id':rid,'origin':flow['origin'],'dst':flow['dst'],'origin_boot':result['origin_boot'],
                                              'seq':result['seq'],'payload_hex':task['payload_hex'],'delivery':'unknown','flow_id':flow['flow_id'],
                                              'packet_index':index,'phase_index':phase,'expected_allow':copy.deepcopy(plan['steps'][phase]['allow']),
                                              'timing_ms':copy.deepcopy(result.get('timing_ms'))}
                                        tracked.append(item); self.event('packet_submitted',**{k:v for k,v in item.items() if k!='payload_hex'}); evidence.submit(item)
                                        phase_sent[phase]=phase_sent.get(phase,0)+1
                                    except InjectCancelled as exc:
                                        self.store.finish_injection(rid,error=str(exc))
                                        update_attempt(self.store,run,rid,int((time.monotonic()-self.started)*1000),'not_sent')
                                        self.event('packet_not_sent',flow_id=flow['flow_id'],request_id=rid,packet_index=index,phase_index=phase,reason=str(exc))
                                    except Exception as exc:
                                        if not committed: self.store.finish_injection(rid,error=str(exc))
                                        update_attempt(self.store,run,rid,int((time.monotonic()-self.started)*1000),'recording_failed' if committed else 'unknown')
                                        uncertain_writes.add(flow['origin'])
                                        self.event('packet_recording_failed' if committed else 'packet_outcome_unknown',flow_id=flow['flow_id'],request_id=rid,packet_index=index,phase_index=phase,origin=flow['origin'],dst=flow['dst'])
                                        failures.append(exc)
                            if failures: raise ValueError('multi-flow send outcome unknown; no retry') from failures[0]
                    for a,b in ([] if task and task['mode']=='multi_flow_v1' else plan['steps'][phase]['traffic']):
                        if self.stop_event.is_set() or (task and task['mode']=='manual' and user_sent): break
                        refresh_if_due()
                        if self.stop_event.is_set(): break
                        if time.monotonic()-min(verified)>SSH_BOUND_S: raise ValueError('pre-send verification expired; no send')
                        # Do not transmit for an obsolete phase if applying/sending took too long.
                        if phase+1<len(plan['steps']) and time.monotonic()-start>=plan['steps'][phase+1]['at_s']: break
                        origin,dst=plan['nodes'][a],plan['nodes'][b]
                        if task:
                            if (origin,dst)!=(task['origin'],task['dst']): raise ValueError('task endpoints changed')
                            raw=bytes.fromhex(task['payload_hex']); packet_index+=1
                            rid=task['request_id'] if packet_index==1 else 'mob_'+run+'_'+str(packet_index)
                        else:
                            packet_index+=1; rid='mob_'+uuid.uuid4().hex; raw=('M072-'+rid).encode()
                        if not task or packet_index>1:
                            claim,_=self.store.claim_injection(rid,origin,dst,hashlib.sha256(raw).hexdigest(),len(raw))
                            if claim!='claimed': raise ValueError('packet request already reserved')
                        if self.stop_event.is_set() or (task and time.monotonic()-start >= plan['duration_s']):
                            self.store.finish_injection(rid,error='stopped or expired before send; no retry')
                            if task and not self.stop_event.is_set() and task['mode']=='manual': failure='task expired before send'
                            self.event('packet_not_sent',request_id=rid,packet_index=packet_index,phase_index=phase,reason='stopped before send' if self.stop_event.is_set() else 'duration elapsed before send')
                            attempted=True; break
                        attempted=True
                        deadline=(min(start+plan['duration_s'],start+plan['steps'][phase+1]['at_s']) if phase+1<len(plan['steps']) else start+plan['duration_s']) if task and task['mode']=='script' else None
                        self._progress('sending')
                        try: result=self.injector.send(origin,dst,raw.hex(),rid,_owner=run,_cancel_event=self.stop_event,_deadline=deadline)
                        except InjectCancelled as exc:
                            if not self.stop_event.is_set(): phase_empty_reason='phase_elapsed_before_device_send'
                            self.store.finish_injection(rid,error=str(exc))
                            self.event('packet_not_sent',request_id=rid,packet_index=packet_index,phase_index=phase,reason=str(exc))
                            break
                        except Exception as exc:
                            self.store.finish_injection(rid,error=str(exc)); raise
                        self.store.finish_injection(rid,result=result)
                        if result['origin_boot'] != boots[origin]:
                            raise ValueError('source board restarted after preflight; send outcome recorded')
                        if task:
                            user_sent=True
                            if task['mode']=='manual': manual_done_at=time.monotonic()+MANUAL_HOLD_S
                        tracked.append({'request_id':rid,'origin':origin,'dst':dst,'origin_boot':result['origin_boot'],
                                        'seq':result['seq'],'payload_hex':raw.hex(),'delivery':'unknown',
                                        'packet_index':packet_index,'phase_index':phase,'expected_allow':copy.deepcopy(plan['steps'][phase]['allow']),
                                        'timing_ms':copy.deepcopy(result.get('timing_ms'))})
                        self.event('packet_submitted',**tracked[-1])
                        phase_sent[phase]=phase_sent.get(phase,0)+1
                        evidence.submit(tracked[-1])
                    next_tick=max(tick+1,int((time.monotonic()-tick_anchor)*1000//plan['tick_ms'])+1)
                    if task and task['mode'] in ('script','multi_flow_v1') and next_tick>tick+1: self.event('intervals_skipped',count=next_tick-tick-1,phase=phase)
                    tick=next_tick
                self._progress('waiting','manual_hold' if manual_done_at is not None else 'next_interval')
                refresh_if_due()
                waits=[tick_anchor+tick*plan['tick_ms']/1000-time.monotonic(), start+plan['duration_s']-time.monotonic()]
                if phase+1<len(plan['steps']): waits.append(start+plan['steps'][phase+1]['at_s']-time.monotonic())
                if armed: waits.append(min(last_lease.values())+renewal_delay(len(armed))-time.monotonic())
                self.stop_event.wait(max(.01,min(waits)))
        except Exception as exc:
            failure=str(exc)[:300]
        finally:
            if task and task['mode'] in ('script','multi_flow_v1') and 'phase' in locals() and phase>=0 and not phase_sent.get(phase):
                reason=('stopped_before_submission' if self.stop_event.is_set() else 'failed_before_submission' if failure else phase_empty_reason or 'duration_elapsed_before_submission')
                self.event('phase_no_submission',phase=phase,reason=reason)
            if task and not attempted:
                try: self.store.finish_injection(task['request_id'],error='task ended before send; no automatic retry')
                except Exception: failure=failure or 'injection bookkeeping failed before send'
            failed_restore=[]
            with self.lock:
                self.plan_stopped=time.monotonic() if self.plan_started is not None else None
                self._progress('restoring' if armed else 'finishing',force=True)
                self.data.update(phase_state='restoring' if armed else 'unapplied',target_phase_index=None,phase_index=None,phase_at_s=None,
                                 restoration='restoring' if armed else 'not_required')
            if armed: self.event('restoration_started',nodes=len(armed))
            # Each board has an independent lease; serialize clear/readback per board,
            # wait for every started worker before deciding whether to release busy.
            if armed:
                try:
                    with concurrent.futures.ThreadPoolExecutor(max_workers=len(armed),thread_name_prefix='mobility-restore') as pool:
                        pending={pool.submit(self.lease_adapter.release,client,mac,run):mac for mac in reversed(armed)}
                        for future in concurrent.futures.as_completed(pending):
                            mac=pending[future]
                            try: future.result()
                            except Exception: failed_restore.append(mac)
                except Exception:
                    # A dispatch failure can leave started operations unconfirmed.
                    failed_restore=list(armed)
                    self.event('restoration_unconfirmed',reason='restore_dispatch_failed')
            for mac in reversed(armed):
                if mac in uncertain_writes and mac not in failed_restore:
                    failed_restore.append(mac)
                    self.event('restoration_unconfirmed',observer=mac,reason='uncertain_write_may_arrive_late')
            if armed: self.event('restoration_finished',failed=len(failed_restore))
            # Cache observation is independent; never wait for it before restoring filters.
            if 'evidence' in locals(): evidence.finish()
            # Keep this Studio instance busy if any device's restoration is unknown.
            if not failed_restore:
                self.injector.release_mobility(run)
            with self.lock:
                self.data['elapsed_ms']=int((time.monotonic()-self.started)*1000)
                self.data['restoration']='failed' if failed_restore else 'restored' if armed else 'not_required'
                self.data['phase_state']='unknown' if failed_restore else 'restored' if armed else 'unapplied'
                self.data['state']='failed' if failure or failed_restore else 'completed'
                self.data['error']=failure or ('filter restore failed: '+','.join(failed_restore) if failed_restore else None)
                self.data['completion_reason']='failed' if failure or failed_restore else 'stopped' if self.stop_event.is_set() else 'finished'
                for node in self.data['nodes']:
                    if node['mac'] in armed:
                        node['state']='restore_unconfirmed' if node['mac'] in failed_restore else 'restored'
                if task:
                    try:
                        with self.store.lock:
                            self.store.db.execute('UPDATE mobility_user_requests SET state=?,error=?,restoration=? WHERE request_id=?',
                                (self.data['state'],self.data['error'],self.data['restoration'],task['request_id']))
                            self.store.db.commit()
                    except Exception:
                        self.data['state']='failed'; self.data['completion_reason']='failed'
                        self.data['error']=self.data['error'] or 'task state persistence failed; no automatic retry'
                self.data['finished_at_ms']=int(time.time()*1000)
                self._progress('failed' if self.data['state']=='failed' else 'stopped' if self.data['completion_reason']=='stopped' else 'finished',force=True)
