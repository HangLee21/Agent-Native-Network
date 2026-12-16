import unittest
from lora_source_evidence import capture,observe
from remote_execution import Adapters
SRC='02:00:00:00:00:8a';DST='02:00:00:00:00:8b';COMMAND={'src':SRC,'dst':DST,'payload_hex':'6869'}
ENTRY={'target_boot':42,'report_seq':11,'cmd_id':'0000000000001234'}
class Clock:
 def __init__(self):self.now=0
 def __call__(self):return self.now
 def sleep(self,seconds):self.now+=seconds
class Client:
 def __init__(self,row=None):self.row=row
 def call(self,mac,cmd,args,rid,timeout=5):
  if cmd=='info':return {'boot_id':42,'monotonic_ms':1000}
  if args['after']==0:return {'observer':SRC,'boot_id':42,'source':'reader_cache','age_ms':5,'latest_cursor':9,'oldest_cursor':1,'records':[]}
  rows=[self.row] if self.row else []
  return {'observer':SRC,'boot_id':42,'records':rows,'after':rows[-1]['cursor'] if rows else args['after']}
def row(**changes):
 v={'kind':'source_admitted','origin':SRC,'origin_boot':42,'dst':DST,'payload_hex':'6869','at_ms':1001,'cursor':10,'seq':18};v.update(changes);return v
def gateway(receipt=True):
 result={'cmd_id':ENTRY['cmd_id'],'gateway_tx_status':'accepted','receipt':None}
 if receipt:result['receipt']={'kind':'LRA3','cmd_id':ENTRY['cmd_id'],'target':SRC,'target_boot':42,'report_seq':11,'status':2,'duplicate':False}
 return lambda *args:{'commands':[result]}
class Tests(unittest.TestCase):
 def test_new_matching_source_after_real_node_ack(self):
  c=Client(row());baseline=capture(c,COMMAND);clock=Clock();self.assertEqual(observe(c,COMMAND,ENTRY,baseline,gateway(),8780,clock=clock,sleep=clock.sleep),{'origin_boot':42,'packet_seq':18})
 def test_old_record_wrong_payload_or_no_ack_cannot_confirm(self):
  for record,ack in ((row(at_ms=999),True),(row(payload_hex='00'),True),(row(),False)):
   c=Client(record);clock=Clock();self.assertIsNone(observe(c,COMMAND,ENTRY,capture(c,COMMAND),gateway(ack),8780,clock=clock,sleep=clock.sleep,timeout=2))
 def test_wrong_boot_never_confirms(self):
  c=Client(row());clock=Clock();self.assertIsNone(observe(c,COMMAND,dict(ENTRY,target_boot=43),capture(c,COMMAND),gateway(),8780,clock=clock,sleep=clock.sleep))
 def test_adapter_correlates_lora_source_and_destination(self):
  class Fleet(Client):
   def call(self,mac,cmd,args,rid,timeout=5):
    if mac==DST and cmd=='info':return {'boot_id':43}
    if mac==DST and cmd=='cached_find':return {'source':'reader_cache','observer':DST,'boot_id':43,'age_ms':1,'stale':False,'records':[{'kind':'destination_received','cursor':2,'origin':SRC,'origin_boot':42,'seq':18,'dst':DST,'payload_hex':'6869'}]}
    return super().call(mac,cmd,args,rid,timeout)
  client=Fleet(row());calls=[]
  def req(port,method,path,body=None):
   calls.append((method,path))
   if path.endswith('/topology'):return {'receiver':{'worker_state':'running','gateway_observed':True,'route_ready':True},'reports':[{'report':{'observer_id':SRC},'pc_receive_age_ms':1}]}
   if path.endswith('/commands'):return dict(gateway()(),schema='lora.commands.v1')
   return {'ok':True,'command':dict(ENTRY,target=SRC,dst=DST,payload_hex='6869')}
  cfg={'topology_http_port':8780,'lora':{'enabled':True,'http_port':8780,'tx_config':{'freq':470.0,'rfch':0}},'tailscale':{'mapping':'fake'}}
  adapter=Adapters(cfg,request=req,tailnet_factory=lambda _:client);command=dict(COMMAND,transport='lora')
  result=adapter.lora(command);self.assertEqual(result['status'],'source_accepted');self.assertEqual(result['packet_seq'],18)
  self.assertEqual(adapter.destination_receipt(command,result)['kind'],'destination_received');self.assertEqual(sum(m=='POST' for m,p in calls),1)
 def test_rhf_refuses_mismatched_or_missing_radio_before_post(self):
  for radio in ({'freq':471.0,'datr':'SF7BW125'},{'freq':float('nan'),'datr':'SF7BW125'},{'freq':470.0,'datr':'SF8BW125'},{}):
   calls=[]
   def req(port,method,path,body=None):
    calls.append(method)
    if path.endswith('/topology'):return {'receiver':{'worker_state':'running','gateway_observed':True,'route_ready':True},'reports':[{'report':{'observer_id':SRC},'pc_receive_age_ms':1,'lora':radio}]}
    return {'schema':'lora.commands.v1'}
   cfg={'topology_http_port':8780,'rhf_remote_receiver':True,'lora':{'enabled':True,'http_port':8780,'tx_config':{'freq':470.0,'rfch':0}},'tailscale':{'mapping':'fake'}}
   out=Adapters(cfg,request=req,tailnet_factory=lambda _:Client()).lora(dict(COMMAND,transport='lora'))
   self.assertEqual(out['reason'],'source_radio_settings_mismatch');self.assertNotIn('POST',calls)
if __name__=='__main__':unittest.main()
