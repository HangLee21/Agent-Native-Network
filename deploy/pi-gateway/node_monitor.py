"""Bounded read-only live node evidence for cloud control availability."""
from concurrent.futures import ThreadPoolExecutor, as_completed
import copy
import logging
import re
import threading
import time
import uuid

from remote_execution import local_json, node_inventory
from tailnet_client import TailnetClient

LOG = logging.getLogger(__name__)


class NodeMonitor:
    def __init__(self, config, *, request=local_json, client_factory=TailnetClient, clock=time.monotonic):
        self.config=config;self.request=request;self.client_factory=client_factory;self.clock=clock
        self.lock=threading.Lock();self.snapshot=None;self.sample_at=None;self.health={};self.tracker={}
        self.stop=threading.Event();self.thread=None

    def _probe(self, client, mac):
        try:
            info=client.call(mac,'info',{},uuid.uuid4().hex,timeout=6)
            caps=info.get('tailnet_control')
            checks=(('identity',info.get('ok') is True and info.get('cmd')=='info' and info.get('node_id')==mac),
                    ('boot',type(info.get('boot_id')) is int and 1<=info['boot_id']<=0xffffffff),
                    ('mode',info.get('mode')=='active'),('radio',info.get('radio') is True),
                    ('link_mode',info.get('link_mode_active')=='espnow'),('stopping',info.get('stopping') is not True),
                    ('filter',info.get('link_filter_enabled') is False),
                    ('lease',isinstance(caps,dict) and caps.get('lease_state')=='none'))
            reason=next((name for name,ok in checks if not ok),None)
            return {'ready':reason is None,'boot_id':info.get('boot_id'),'at':self.clock(),'reason':reason}
        except Exception:
            return {'ready':False,'boot_id':None,'at':self.clock(),'reason':'info_unavailable'}

    def refresh_once(self):
        port=self.config.get('topology_http_port')
        if type(port) is not int or not 1024<=port<=65535:raise ValueError('invalid topology port')
        snapshot=self.request(port,'GET','/api/v1/lora/topology')
        # Validate before allowing an untrusted response to replace known state.
        node_inventory(snapshot,[],{})
        now=self.clock()
        with self.lock:
            for row in snapshot['reports']:
                if not isinstance(row,dict) or not isinstance(row.get('report'),dict):continue
                r=row['report'];mac=r.get('observer_id');boot=r.get('observer_boot');seq=r.get('report_seq');age=row.get('pc_receive_age_ms')
                if (not isinstance(mac,str) or type(boot) is not int or not 1<=boot<=0xffffffff or
                        type(seq) is not int or not 1<=seq<=0xffffffff or type(age) is not int or age<0):continue
                previous=self.tracker.get(mac)
                base=now-age/1000
                if previous is None:
                    self.tracker[mac]={'boot':boot,'seq':seq,'base':base,'verified':False,'retired':set(),'locked':False}
                elif previous['locked']:
                    previous['verified']=False
                elif boot!=previous['boot']:
                    if boot in previous['retired'] or len(previous['retired'])>=8:
                        previous['verified']=False;previous['locked']=True
                    else:
                        retired=previous['retired'] | {previous['boot']}
                        self.tracker[mac]={'boot':boot,'seq':seq,'base':base,'verified':False,'retired':retired,'locked':False}
                elif 0<((seq-previous['seq']) % 0xffffffff)<0x80000000:
                    self.tracker[mac]={'boot':boot,'seq':seq,'base':base,'verified':True,'retired':previous['retired'],'locked':False}
                elif boot==previous['boot'] and seq==previous['seq']:
                    previous['base']=min(previous['base'],base)
                else:
                    previous['verified']=False
            self.snapshot=snapshot;self.sample_at=now
        cfg=self.config.get('tailscale',{})
        try:
            if cfg.get('manual_contract_verified') is not True:raise ValueError('manual contract not verified')
            client=self.client_factory(cfg['mapping'])
            observed={row.get('report',{}).get('observer_id') for row in snapshot['reports']
                      if isinstance(row,dict) and isinstance(row.get('report'),dict)}
            mapped=[mac for mac in client.nodes if mac in observed]
        except Exception:
            with self.lock:self.health={}
            return
        with self.lock:self.health={k:v for k,v in self.health.items() if k in mapped}
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures={pool.submit(self._probe,client,mac):mac for mac in mapped}
            for future in as_completed(futures):
                mac=futures[future]
                with self.lock:self.health[mac]=future.result()

    def _current_view(self,modes):
        with self.lock:
            snapshot=copy.deepcopy(self.snapshot);at=self.sample_at;health=dict(self.health);tracker=copy.deepcopy(self.tracker)
        if snapshot is None:return [],tracker,{}
        now=self.clock()
        elapsed=max(0,int((now-at)*1000))
        verified={}
        for row in snapshot['reports']:
            if not isinstance(row,dict) or not isinstance(row.get('report'),dict):continue
            r=row['report'];mac=r.get('observer_id')
            if not isinstance(mac,str):continue
            tracked=tracker.get(mac)
            if tracked and r.get('observer_boot')==tracked['boot'] and r.get('report_seq')==tracked['seq']:
                age=row.get('pc_receive_age_ms')
                if type(age) is int and age>=0:
                    # The snapshot age is reset to its local monotonic lower bound.
                    row['pc_receive_age_ms']=max(age,max(0,int((at-tracked['base'])*1000)))
                verified[mac]=tracked['verified']
        evidence={mac:{'ready':v['ready'],'boot_id':v['boot_id'],
                       'health_age_ms':max(0,int((now-v['at'])*1000))} for mac,v in health.items()}
        diagnostic={'health':health,'now':now,'receiver':snapshot.get('receiver',{})}
        return node_inventory(snapshot,modes,evidence,elapsed,verified),tracker,diagnostic

    def current(self,modes):
        return self._current_view(modes)[0]

    def can_execute(self, command, modes):
        request_id=command.get('request_id')
        if not isinstance(request_id,str) or not re.fullmatch(r'[A-Za-z0-9_-]{8,96}',request_id):request_id='unknown'
        def reject(stage,reason):
            LOG.warning('pre_dispatch_rejected request_id=%s stage=%s reason=%s',request_id,stage,reason)
            return False
        def capture(stage):
            view,tracker,diagnostic=self._current_view(modes)
            nodes={n['mac']:n for n in view}
            src,dst=nodes.get(command['src']),nodes.get(command['dst'])
            source_track=tracker.get(command['src']);track=tracker.get(command['dst'])
            source_valid=bool(source_track and source_track.get('verified') and src and
                              source_track['boot']==src['observer_boot'] and source_track['seq']==src['report_seq'])
            valid=bool(track and track.get('verified') and dst and
                       track['boot']==dst['observer_boot'] and track['seq']==dst['report_seq'])
            checks=(('source_missing',bool(src)),('destination_missing',bool(dst)),
                    ('source_identity_unverified',source_valid),('destination_identity_unverified',valid),
                    ('destination_age_invalid',bool(dst) and type(dst.get('observed_age_ms')) is int),
                    ('destination_stale',bool(dst) and type(dst.get('observed_age_ms')) is int and dst['observed_age_ms']<30000))
            reason=next((name for name,ok in checks if not ok),None)
            if reason is not None:
                reject(stage,reason);return None
            if src.get(command['transport']) is not True:
                reason='source_mode_unavailable'
                if command['transport']=='tailscale':
                    health=diagnostic['health'].get(command['src']);receiver=diagnostic['receiver']
                    if 'tailscale' not in modes:reason='tailscale_not_enabled'
                    elif receiver.get('worker_state')!='running' or receiver.get('gateway_observed') is not True:reason='gateway_unavailable'
                    elif type(src.get('observed_age_ms')) is not int or src['observed_age_ms']>=30000:reason='source_report_stale'
                    elif not health:reason='source_probe_missing'
                    elif health.get('boot_id')!=src.get('observer_boot'):reason='source_probe_boot_mismatch'
                    elif type(health.get('at')) not in (int,float) or diagnostic['now']-health['at']>=30:reason='source_probe_stale'
                    elif health.get('ready') is not True:
                        detail=health.get('reason')
                        reason='source_probe_'+detail if detail in ('identity','boot','mode','radio','link_mode','stopping','filter','lease','info_unavailable') else 'source_probe_unready'
                reject(stage,reason);return None
            return src,dst
        before=capture('before_probe')
        if before is None:return False
        if command['transport']=='tailscale':
            try:
                client=self.client_factory(self.config['tailscale']['mapping'])
                info=self._probe(client,command['src'])
                after=capture('after_probe')
                if after is None:return False
                if info['ready'] is not True:return reject('source_probe',info.get('reason') or 'not_ready')
                identity=lambda node:(node['mac'],node['node_number'],node['observer_boot'])
                def same_or_forward(old,new):
                    delta=(new['report_seq']-old['report_seq']) % 0xffffffff
                    return delta==0 or delta<0x80000000
                if info['boot_id']!=after[0]['observer_boot']:return reject('after_probe','source_boot_mismatch')
                if not all(identity(old)==identity(new) for old,new in zip(before,after)):
                    return reject('after_probe','identity_changed')
                if not all(same_or_forward(old,new) for old,new in zip(before,after)):
                    return reject('after_probe','sequence_regressed')
                return True
            except Exception:
                return reject('source_probe','exception')
        return True

    def start(self):
        def loop():
            while not self.stop.is_set():
                try:self.refresh_once()
                except Exception:pass
                self.stop.wait(3)
        self.thread=threading.Thread(target=loop,name='remote-node-monitor',daemon=True)
        self.thread.start()

    def close(self):
        self.stop.set()
        if self.thread:self.thread.join(1)
