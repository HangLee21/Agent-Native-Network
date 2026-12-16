import tempfile,unittest
from pathlib import Path
from remote_worker import Worker
from remote_execution import Adapters,ExecutionStore
from test_lora_source_evidence import SRC,DST,ENTRY,Client,row,gateway

class Fleet(Client):
 def __init__(self,*args):super().__init__(row())
 def call(self,mac,cmd,args,rid,timeout=5):
  if mac==DST and cmd=='info':return {'boot_id':43}
  if mac==DST and cmd=='cached_find':return {'source':'reader_cache','observer':DST,'boot_id':43,'age_ms':1,'stale':False,'records':[{'kind':'destination_received','cursor':2,'origin':SRC,'origin_boot':42,'seq':18,'dst':DST,'payload_hex':'6869'}]}
  return super().call(mac,cmd,args,rid,timeout)
class Monitor:
 def current(self,modes):return []
 def can_execute(self,cmd,modes):return cmd['transport'] in modes
class FakeCloud:
 def __init__(self,cmd):self.cmd=cmd;self.reports=[]
 def post(self,path,body,timeout=8):
  if '/poll' in path:
   cmd=self.cmd;self.cmd=None;return {'command':dict(cmd,claim_id='a'*64) if cmd else None}
  self.reports.append(body);return {'request_id':'test-lora-123','state':body['state']}
class TestWorker(unittest.TestCase):
 def setUp(self):
  self.cmd={'request_id':'test-lora-123','site_id':'lab_01','gateway_id':'gateway_1','transport':'lora','src':SRC,'dst':DST,'payload_hex':'6869'};self.calls=[]
  self.cfg={'topology_http_port':8780,'lora':{'enabled':True,'http_port':8780,'tx_config':{'freq':470.0,'rfch':0}},'tailscale':{'mapping':'fake'}}
 def request(self,port,method,path,body=None):
  self.calls.append((method,path))
  if path.endswith('/topology'):return {'receiver':{'worker_state':'running','gateway_observed':True,'route_ready':True},'reports':[{'report':{'observer_id':SRC},'pc_receive_age_ms':1}]}
  if path.endswith('/commands'):return dict(gateway()(),schema='lora.commands.v1')
  return {'ok':True,'command':dict(ENTRY,target=SRC,dst=DST,payload_hex='6869')}
 def test_real_worker_reports_source_then_exact_destination(self):
  with tempfile.TemporaryDirectory() as td:
   cloud=FakeCloud(self.cmd);adapter=Adapters(self.cfg,request=self.request,tailnet_factory=Fleet)
   w=Worker(Path(td),{'site_id':'lab_01','gateway_id':'gateway_1'},['lora'],cloud,adapter,Monitor())
   try:
    w.step();w.step();w.step();w.db.execute("update work set due=0 where request_id='test-lora-123'");w.step();w.step()
    self.assertEqual([x['state'] for x in cloud.reports],['submitted','received'])
    self.assertEqual(cloud.reports[0]['source']['seq'],18);self.assertEqual(cloud.reports[1]['receipt']['seq'],18)
    self.assertEqual(sum(method=='POST' for method,path in self.calls),1)
   finally:w.close()
 def test_ambiguous_gateway_post_never_retries(self):
  def interrupted(port,method,path,body=None):
   if method=='POST':self.calls.append((method,path));raise TimeoutError('after transmit')
   return self.request(port,method,path,body)
  with tempfile.TemporaryDirectory() as td:
   store=ExecutionStore(Path(td)/'execution.sqlite');adapter=Adapters(self.cfg,request=interrupted,tailnet_factory=Fleet)
   try:
    self.assertEqual(store.execute(self.cmd,adapter)['status'],'unknown');self.assertEqual(store.execute(self.cmd,adapter)['status'],'unknown')
    self.assertEqual(sum(method=='POST' for method,path in self.calls),1)
   finally:store.close()
if __name__=='__main__':unittest.main()
