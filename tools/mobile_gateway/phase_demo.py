"""Bounded, non-atomic legacy filter demo. Never use as a safety barrier."""
import concurrent.futures
import hashlib
import json
import re
import sqlite3
import threading
import time
import uuid

MAC=re.compile(r'^(?:[0-9a-f]{2}:){5}[0-9a-f]{2}$')
RID=re.compile(r'^[A-Za-z0-9_-]{8,64}$')
TTL_MS=120000

def validate(body):
    if not isinstance(body,dict) or set(body)!={'request_id','bindings','payload_hex','interval_ms','phase_wait_ms','active_duration_ms'}:
        raise ValueError('invalid_request')
    if not isinstance(body['request_id'],str) or not RID.fullmatch(body['request_id']): raise ValueError('invalid_request_id')
    nodes=body['bindings']
    if not isinstance(nodes,dict) or set(nodes)!={'A','B','C','D'} or any(not isinstance(v,str) or not MAC.fullmatch(v) for v in nodes.values()) or len(set(nodes.values()))!=4: raise ValueError('four_distinct_nodes_required')
    payload=body['payload_hex']
    if not isinstance(payload,str) or not re.fullmatch(r'(?:[0-9a-fA-F]{2}){1,154}',payload): raise ValueError('invalid_payload')
    for key in ('interval_ms','phase_wait_ms','active_duration_ms'):
        if type(body[key]) is not int or body[key]<1000 or body[key]>40000: raise ValueError('invalid_timing')
    if body['phase_wait_ms']+body['active_duration_ms']>40000: raise ValueError('demo_duration_exceeds_40s')
    return nodes,payload.lower()

def run(client_factory, db_path, body, stop=None, emit=None):
    nodes,payload=validate(body); stop=stop or threading.Event(); emit=emit or (lambda event:None)
    with open(db_path,'x',encoding='utf-8'): pass
    db=sqlite3.connect(db_path)
    db.execute('CREATE TABLE events (seq INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, value TEXT)'); db.commit()
    journal_failed=False
    def event(kind,**value):
        nonlocal journal_failed
        item={'kind':kind,'at_ms':int(time.monotonic()*1000),**value}
        try:
            db.execute('INSERT INTO events(kind,value) VALUES (?,?)',(kind,json.dumps(item))); db.commit()
        except Exception:
            journal_failed=True
        if kind=='finished' and journal_failed: item['restoration']='unknown'
        try: emit(item)
        except Exception: journal_failed=True
        return not journal_failed
    def checkpoint(kind,**value):
        if not event(kind,**value): raise ValueError('event_log_unavailable')
    def call(mac,cmd,args):
        return client_factory().call(mac,cmd,args,uuid.uuid4().hex,timeout=12)
    def parallel(fn,items):
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(items)) as pool:
            futures=[pool.submit(fn,item) for item in items]
            result=[]
            for future in futures:
                try: result.append((True,future.result()))
                except Exception: result.append((False,None))
            return result
    macs=list(nodes.values()); boots={}; applied=set(); uncertain=False; completion='failed'; restoration='not_needed'
    lease='demo_'+uuid.uuid4().hex
    try:
        checkpoint('preflight_started')
        checks=parallel(lambda mac:call(mac,'info',{}),macs)
        for mac,(ok,info) in zip(macs,checks):
            caps=info.get('tailnet_control',{}) if ok and isinstance(info,dict) else {}
            if (not ok or info.get('ok') is not True or info.get('cmd')!='info' or info.get('node_id')!=mac or
                type(info.get('boot_id')) is not int or info['boot_id']<=0 or info.get('link_filter_enabled') is not False or
                caps.get('filter_lease_supported') is not True or caps.get('lease_state')!='none' or
                caps.get('lease_id') is not None or type(caps.get('ttl_max_ms')) is not int or caps['ttl_max_ms']<TTL_MS):
                raise ValueError('preflight_unavailable_or_busy')
            boots[mac]=info['boot_id']
        if stop.is_set(): completion='stopped'; return
        phase_pairs=[(('A','B'),('C','D')),(('A','C'),('C','B'),('C','D'))]
        for phase,pairs in enumerate(phase_pairs):
            if stop.is_set(): completion='stopped'; break
            allow={mac:[] for mac in macs}
            for a,b in pairs: allow[nodes[a]].append(nodes[b]);allow[nodes[b]].append(nodes[a])
            checkpoint('phase_transitioning',phase=phase,expected_allow=allow)
            checkpoint('filter_dispatch_reserved',phase=phase,nodes=macs)
            writes=parallel(lambda mac:call(mac,'link_filter',{'allow':sorted(allow[mac]),'lease_id':lease,'ttl_ms':TTL_MS}),macs)
            for mac,(ok,reply) in zip(macs,writes):
                if ok and isinstance(reply,dict) and reply.get('ok') is True and reply.get('cmd')=='link_filter' and reply.get('node_id')==mac and reply.get('link_filter_enabled') is True:
                    applied.add(mac)
                else: uncertain=True
            if uncertain: raise ValueError('filter_write_unconfirmed')
            checks=parallel(lambda mac:call(mac,'info',{}),macs)
            for mac,(ok,info) in zip(macs,checks):
                caps=info.get('tailnet_control',{}) if ok and isinstance(info,dict) else {}
                if not ok or info.get('boot_id')!=boots[mac] or info.get('link_filter_enabled') is not True or caps.get('lease_state')!='active' or caps.get('lease_id')!=lease:
                    uncertain=True; raise ValueError('filter_readback_unconfirmed')
            checkpoint('phase_applied',phase=phase,expected_only=True)
            duration=body['phase_wait_ms' if phase==0 else 'active_duration_ms']/1000
            end=time.monotonic()+duration
            while not stop.is_set() and time.monotonic()<end:
                start=time.monotonic(); requests=[uuid.uuid4().hex,uuid.uuid4().hex]
                flows=[('flow_1',nodes['A'],nodes['B']),('flow_2',nodes['C'],nodes['D'])]
                checkpoint('send_dispatch_reserved',phase=phase,request_ids=requests)
                barrier=threading.Barrier(2,timeout=5)
                def send(item):
                    i,(flow,src,dst)=item; client=client_factory(); barrier.wait()
                    if stop.is_set(): return {'skipped':True}
                    began=time.monotonic_ns()
                    reply=client.call(src,'send',{'dst':dst,'payload_hex':payload},requests[i],timeout=12)
                    ended=time.monotonic_ns();seq=reply.get('packet_seq')
                    if (reply.get('ok') is not True or reply.get('cmd')!='send' or reply.get('origin')!=src or reply.get('dst')!=dst or
                        reply.get('origin_boot')!=boots[src] or type(seq) is not int or not 1<=seq<=0xffffffff): raise ValueError('send_identity_unconfirmed')
                    return {'flow_id':flow,'request_id':requests[i],'origin':src,'dst':dst,'origin_boot':boots[src],
                            'seq':seq,'destination_boot':boots[dst],'payload_sha256':hashlib.sha256(bytes.fromhex(payload)).hexdigest(),
                            'started_ns':began,'finished_ns':ended,'delivery':'unknown'}
                results=parallel(send,list(enumerate(flows)))
                for i,(ok,result) in enumerate(results):
                    if ok and result.get('skipped'): event('send_skipped',phase=phase,flow_id=flows[i][0],request_id=requests[i])
                    elif ok: event('source_accepted',phase=phase,**result)
                    else: uncertain=True;event('send_unknown',phase=phase,flow_id=flows[i][0],request_id=requests[i])
                if uncertain: raise ValueError('send_unconfirmed')
                if journal_failed: raise ValueError('event_log_unavailable')
                if stop.is_set(): completion='stopped';break
                remaining=min(end-time.monotonic(),max(0,body['interval_ms']/1000-(time.monotonic()-start)))
                if remaining>0: stop.wait(remaining)
        else: completion='completed'
        if stop.is_set() and completion!='completed': completion='stopped'
    except Exception as exc:
        event('error',reason=str(exc) if isinstance(exc,ValueError) else 'outcome_unknown')
    finally:
        if applied:
            restoration='restoring';event('restoration_started',nodes=sorted(applied))
            def clear(mac):
                call(mac,'link_filter',{'clear':True,'lease_id':lease})
                info=call(mac,'info',{})
                caps=info.get('tailnet_control',{})
                if info.get('boot_id')!=boots[mac] or info.get('link_filter_enabled') is not False or caps.get('lease_state')!='none': raise ValueError('restore_unconfirmed')
            done=parallel(clear,sorted(applied))
            restoration='restored' if not uncertain and not journal_failed and all(ok for ok,_ in done) else 'unknown'
        elif uncertain or journal_failed: restoration='unknown'
        event('finished',state=completion,restoration=restoration,remote_phase_barrier=False)
        try: db.close()
        except Exception: journal_failed=True
        if journal_failed: restoration='unknown'
        return {'state':completion,'restoration':restoration,'journal_failed':journal_failed}
