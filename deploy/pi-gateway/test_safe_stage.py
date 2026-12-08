import tempfile
import threading
import unittest
from pathlib import Path
from scenario_journal import ScenarioJournal
from remote_execution import ExecutionStore
from safe_stage import execute

A='02:00:00:00:00:01'; B='02:00:00:00:00:02'; C='02:00:00:00:00:03'

class Clock:
    def __init__(self): self.now=0
    def __call__(self): return self.now
    def wait(self, n): self.now+=n

class Client:
    nodes={A:'a',B:'b',C:'c'}
    simulation_only=True
    def __init__(self, *, safe=True, lost_open=None, stop=None):
        self.safe=safe;self.lost_open=lost_open;self.stop=stop;self.calls=[];self.filtered=set();self.seq=0
    def entry_attested(self, node): return self.safe
    def observe(self,origin,boot,seq,dst,payload):
        return {'origin':origin,'origin_boot':boot,'seq':seq,'dst':dst,'payload_hex':payload,'observer':dst,
                'observer_boot':7,'kind':'destination_received','source':'synthetic_fixture'}
    def call(self,node,cmd,args,request_id,timeout=12):
        self.calls.append((node,cmd,args,request_id))
        if cmd=='info':
            return {'ok':True,'cmd':'info','node_id':node,'boot_id':7,'link_filter_enabled':node in self.filtered,
                    'mode':'active','radio':True,'link_mode_active':'espnow',
                    'tailnet_control':{'safe_phase_v1':self.safe,'guarded_send_v1':self.safe,'legacy_gate_generation':1,
                      'filter_lease_supported':True,'ttl_max_ms':120000,
                      'legacy_control_fenced':True,'lease_state':'active' if node in self.filtered else 'none',
                      'lease_id':'run_0001' if node in self.filtered else None}}
        if cmd=='safe_open':
            self.filtered.add(node)
            if node==self.lost_open: raise TimeoutError('lost')
            return {'generation':0,'token':'a'*32,'expires_boottime':120.0}
        if cmd=='phase_prepare': return {'generation':args['expected_generation']+1,'token':'b'*32,'expires_boottime':120.0}
        if cmd=='phase_apply': return {'applied':True,'generation':args['generation']}
        if cmd=='safe_close': self.filtered.discard(node);return {'closed':True}
        if cmd=='send_leased':
            if self.stop: self.stop.set()
            self.seq+=1
            return {'ok':True,'cmd':'send','node_id':node,'origin':node,'dst':args['dst'],'origin_boot':7,'packet_seq':self.seq}
        raise AssertionError(cmd)

class StageTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.j=ScenarioJournal(Path(self.temp.name)/'scenario.db');self.addCleanup(self.j.close)
        self.store=ExecutionStore(Path(self.temp.name)/'execution.db');self.addCleanup(self.store.close)
        self.j.reserve('run_0001',{'run':'fixture'})
        self.clock=Clock();self.stop=threading.Event()
    def go(self,client,mode='shortcut'):
        plan={'mode':mode,'origin':A,'relay':B,'dst':C,'interval_ms':1000,'phase_wait_ms':1000,'active_duration_ms':5000}
        return execute('run_0001',{'plan':plan,'payload_hex':'6869'},client,self.j,self.store,self.stop,
                       clock=self.clock,wait=self.clock.wait)
    def test_legacy_client_rejected_without_writes(self):
        c=Client(safe=False);out=self.go(c)
        self.assertEqual(out['state'],'failed_safe')
        self.assertFalse([x for x in c.calls if x[1]!='info'])
    def test_two_phases_and_stop_restore(self):
        c=Client();out=self.go(c)
        self.assertEqual(out['state'],'completed');self.assertEqual(out['restoration'],'restored')
        applied=[x for x in c.calls if x[1]=='phase_apply'];self.assertEqual(len(applied),3)
        self.assertEqual(set(applied[0][2]['allow']),{B,C})
        self.assertFalse(c.filtered)
        sends=[x for x in c.calls if x[1]=='send_leased'];self.assertGreaterEqual(len(sends),2)
        ids={e['request_id'] for e in out['events'] if e['kind']=='source_accepted'}
        self.assertEqual(ids,{s[3] for s in sends})
    def test_stop_after_first_packet_does_not_start_another(self):
        c=Client(stop=self.stop);out=self.go(c)
        self.assertEqual(out['state'],'stopped');self.assertEqual(out['restoration'],'restored')
        self.assertEqual(len([x for x in c.calls if x[1]=='send_leased']),1)
    def test_lost_open_closes_all_and_preserves_unknown(self):
        c=Client(lost_open=B);out=self.go(c)
        self.assertEqual(out['state'],'unknown');self.assertEqual(out['restoration'],'unknown')
        self.assertEqual({x[0] for x in c.calls if x[1]=='safe_close'}, {A,B,C})
        self.assertFalse([x for x in c.calls if x[1]=='send_leased'])

if __name__=='__main__':unittest.main()
