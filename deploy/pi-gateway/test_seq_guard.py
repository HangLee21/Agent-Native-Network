"""Frozen rx05 worker with synthetic reports and deterministic race injection."""
import copy,tempfile,unittest
from pathlib import Path
from node_monitor import NodeMonitor
from remote_execution import Adapters
from remote_worker import Worker
from test_remote_control import A,B,COMMAND,IDENTITY,FakeCloud

class Clock:
 def __init__(self):self.value=10
 def __call__(self):return self.value
class Fixture:
 def __init__(self,initial=1):
  self.clock=Clock();self.sent=[];self.mutate=None
  self.snapshot={'schema':'lora.topology.v1','receiver':{'worker_state':'running','gateway_observed':True,'route_ready':True},
   'reports':[{'report':{'observer_id':A,'node_number':6,'observer_boot':7,'report_seq':initial},'pc_receive_age_ms':20},
              {'report':{'observer_id':B,'node_number':20,'observer_boot':9,'report_seq':initial},'pc_receive_age_ms':20}]}
  fixture=self
  class Live:
   nodes={A:'fake-a',B:'fake-b'}
   def __init__(self,_):pass
   def call(self,mac,cmd,args,rid,timeout=None):
    if cmd=='send_manual':
     fixture.sent.append(rid)
     return {'ok':True,'cmd':'send','node_id':A,'origin':A,'dst':B,'origin_boot':7,'packet_seq':8}
    if cmd!='info':raise AssertionError('unexpected device call')
    if fixture.mutate and mac==A:
     action=fixture.mutate;fixture.mutate=None;action()
    boot=7 if mac==A else 9
    return {'ok':True,'cmd':'info','node_id':mac,'boot_id':boot,'mode':'active','radio':True,
            'link_mode_active':'espnow','stopping':False,'link_filter_enabled':False,'tailnet_control':{'lease_state':'none'}}
  self.Live=Live
  config={'topology_http_port':8780,'tailscale':{'mapping':'fake','manual_contract_verified':True}}
  self.monitor=NodeMonitor(config,request=lambda *_:copy.deepcopy(self.snapshot),client_factory=Live,clock=self.clock)
  self.monitor.refresh_once()
  for row in self.snapshot['reports']:row['report']['report_seq']+=1
  self.monitor.refresh_once()
  self.adapter=Adapters(config,tailnet_factory=Live)
 def advance(self,index,seq=None):
  row=self.snapshot['reports'][index]['report'];row['report_seq']=seq if seq is not None else row['report_seq']+1
  self.monitor.refresh_once()
 def worker_result(self):
  with tempfile.TemporaryDirectory() as tmp:
   cloud=FakeCloud(COMMAND);cloud.fail_result_once=False
   worker=Worker(Path(tmp),IDENTITY,['tailscale'],cloud,self.adapter,self.monitor)
   try:
    worker.step();worker.step();worker.step()
    result=cloud.reports[-1]
    replay=worker.executions.execute(COMMAND,self.adapter)
    return result,replay
   finally:worker.close()

class Tests(unittest.TestCase):
 def test_real_worker_accepts_verified_same_boot_advances_once(self):
  for which in ('source','destination','both'):
   with self.subTest(which=which):
    f=Fixture()
    def during_probe():
     if which in ('source','both'):f.snapshot['reports'][0]['report']['report_seq']+=1
     if which in ('destination','both'):f.snapshot['reports'][1]['report']['report_seq']+=1
     f.monitor.refresh_once()
    f.mutate=during_probe
    report,replay=f.worker_result()
    self.assertEqual(report['state'],'submitted');self.assertEqual(report['source']['seq'],8)
    self.assertEqual(replay['status'],'source_accepted');self.assertEqual(len(f.sent),1)
 def test_real_worker_accepts_valid_rollover_once(self):
  f=Fixture(initial=0xfffffffe);f.mutate=lambda:f.advance(0,1)
  report,_=f.worker_result();self.assertEqual(report['state'],'submitted');self.assertEqual(len(f.sent),1)
 def test_regressions_during_probe_do_not_send(self):
  cases=('source_stale','destination_stale','source_boot','destination_boot','number_change','mac_change','invalid_age','probe_error','source_unready','seq_backwards')
  for case in cases:
   with self.subTest(case=case):
    f=Fixture()
    def during_probe():
     if case in ('source_stale','destination_stale'):
      f.clock.value+=31
     elif case in ('source_boot','destination_boot'):
      idx=0 if case=='source_boot' else 1
      f.snapshot['reports'][idx]['report']['observer_boot']+=1
      f.advance(idx);f.advance(idx)
     elif case=='number_change':
      f.snapshot['reports'][1]['report']['node_number']=19;f.advance(1)
     elif case=='mac_change':
      with f.monitor.lock:f.monitor.snapshot['reports'][1]['report']['observer_id']='02:00:00:00:00:03'
     elif case=='invalid_age':
      with f.monitor.lock:f.monitor.snapshot['reports'][1]['pc_receive_age_ms']=None
     elif case=='probe_error':raise OSError('synthetic info failure')
     elif case=='source_unready':
      with f.monitor.lock:f.monitor.health[A]['ready']=False
     elif case=='seq_backwards':f.advance(1,1)
    f.mutate=during_probe
    report,_=f.worker_result()
    self.assertEqual(report['state'],'failed');self.assertEqual(report['detail'],'node_capability_or_identity_stale')
    self.assertEqual(f.sent,[])
 def test_sampling_update_between_snapshot_and_later_view_is_safe(self):
  f=Fixture();original=f.monitor._current_view;ran=[]
  def concurrent(modes):
   result=original(modes)
   if not ran:ran.append(True);f.advance(1)
   return result
  f.monitor._current_view=concurrent
  report,_=f.worker_result();self.assertEqual(report['state'],'submitted');self.assertEqual(len(f.sent),1)
 def test_reverse_after_view_fails_even_if_tracker_is_forged_verified(self):
  f=Fixture()
  def during_probe():
   with f.monitor.lock:
    f.monitor.snapshot['reports'][1]['report']['report_seq']=1
    f.monitor.tracker[B]['seq']=1;f.monitor.tracker[B]['verified']=True
  f.mutate=during_probe
  report,_=f.worker_result();self.assertEqual(report['state'],'failed');self.assertEqual(f.sent,[])
