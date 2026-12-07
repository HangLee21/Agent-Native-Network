"""Bounded read-only live node evidence for cloud control availability."""
from concurrent.futures import ThreadPoolExecutor, as_completed
import copy
import threading
import time
import uuid

from remote_execution import local_json, node_inventory
from tailnet_client import TailnetClient


class NodeMonitor:
    def __init__(self, config, *, request=local_json, client_factory=TailnetClient, clock=time.monotonic):
        self.config=config;self.request=request;self.client_factory=client_factory;self.clock=clock
        self.lock=threading.Lock();self.snapshot=None;self.sample_at=None;self.health={};self.tracker={}
        self.stop=threading.Event();self.thread=None

    def _probe(self, client, mac):
        try:
            info=client.call(mac,'info',{},uuid.uuid4().hex,timeout=6)
            caps=info.get('tailnet_control')
            ok=(info.get('ok') is True and info.get('cmd')=='info' and info.get('node_id')==mac and
                type(info.get('boot_id')) is int and 1<=info['boot_id']<=0xffffffff and
                info.get('mode')=='active' and info.get('radio') is True and
                info.get('link_mode_active')=='espnow' and info.get('stopping') is not True and
                info.get('link_filter_enabled') is False and isinstance(caps,dict) and caps.get('lease_state')=='none')
            return {'ready':ok,'boot_id':info.get('boot_id'),'at':self.clock()}
        except Exception:
            return {'ready':False,'boot_id':None,'at':self.clock()}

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

    def current(self,modes):
        with self.lock:
            snapshot=copy.deepcopy(self.snapshot);at=self.sample_at;health=dict(self.health);tracker=copy.deepcopy(self.tracker)
        if snapshot is None:return []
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
        return node_inventory(snapshot,modes,evidence,elapsed,verified)

    def can_execute(self, command, modes):
        def capture():
            nodes={n['mac']:n for n in self.current(modes)}
            src,dst=nodes.get(command['src']),nodes.get(command['dst'])
            with self.lock:
                source_track=self.tracker.get(command['src']);track=self.tracker.get(command['dst'])
                source_valid=bool(source_track and source_track.get('verified') and src and
                                  source_track['boot']==src['observer_boot'] and source_track['seq']==src['report_seq'])
                valid=bool(track and track.get('verified') and dst and
                           track['boot']==dst['observer_boot'] and track['seq']==dst['report_seq'])
            if (not src or not dst or src.get(command['transport']) is not True or not source_valid or not valid or
                    type(dst.get('observed_age_ms')) is not int or dst['observed_age_ms']>=30000):
                return None
            return src,dst
        before=capture()
        if before is None:return False
        if command['transport']=='tailscale':
            try:
                client=self.client_factory(self.config['tailscale']['mapping'])
                info=self._probe(client,command['src'])
                after=capture()
                if after is None or info['ready'] is not True:return False
                identity=lambda node:(node['mac'],node['node_number'],node['observer_boot'],node['report_seq'])
                return (info['boot_id']==after[0]['observer_boot'] and
                        all(identity(old)==identity(new) for old,new in zip(before,after)))
            except Exception:
                return False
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
