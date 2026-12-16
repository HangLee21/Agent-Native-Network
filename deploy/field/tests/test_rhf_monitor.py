import copy, unittest
from node_monitor import NodeMonitor
MAC='02:00:00:00:00:8b'
def snapshot():
 return {'schema':'lora.topology.v1','receiver':{'state':'receiving','gateway_observed':True,'gateway_last_pull_age_ms':100,'recent_threshold_ms':30000},'reports':[{'pc_receive_age_ms':100,'lora':{'freq':470.0,'datr':'SF7BW125'},'report':{'observer_id':MAC,'node_number':10,'observer_boot':42,'report_seq':1}}]}
class Client:
 def __init__(self,path):self.nodes={MAC:'gw-rover01'}
 def call(self,mac,cmd,args,rid,timeout=6):return {'ok':True,'cmd':'info','node_id':mac,'boot_id':42,'mode':'active','radio':True,'link_mode_active':'espnow','stopping':False,'link_filter_enabled':False,'tailnet_control':{'lease_state':'none'}}
class Check(unittest.TestCase):
 def test_rhf_fresh_and_expired(self):
  state=snapshot();m=NodeMonitor({'topology_http_port':8780,'rhf_remote_receiver':True,'lora':{'tx_config':{'freq':470.0,'rfch':0}},'tailscale':{'manual_contract_verified':True,'mapping':'unused'}},request=lambda *a:copy.deepcopy(state),client_factory=Client)
  m.refresh_once();self.assertFalse(m.current(['tailscale'])[0]['tailscale']);state['reports'][0]['report']['report_seq']=2;m.refresh_once();self.assertTrue(m.current(['tailscale'])[0]['tailscale']);self.assertFalse(m.current(['lora'])[0]['lora'])
  state['receiver']['route_ready']=True;state['reports'][0]['report']['report_seq']=3;m.refresh_once();self.assertTrue(m.current(['lora'])[0]['lora'])
  state['reports'][0]['lora']['freq']=471.0;state['reports'][0]['report']['report_seq']=4;m.refresh_once();self.assertFalse(m.current(['lora'])[0]['lora']);self.assertTrue(m.current(['tailscale'])[0]['tailscale'])
  state['reports'][0]['lora']['freq']=float('nan');state['reports'][0]['report']['report_seq']=5;m.refresh_once();self.assertFalse(m.current(['lora'])[0]['lora'])
  state['receiver']['gateway_last_pull_age_ms']=30000;state['reports'][0]['report']['report_seq']=3;m.refresh_once();self.assertFalse(m.current(['tailscale'])[0]['tailscale'])
 def test_no_opt_in(self):
  state=snapshot();m=NodeMonitor({'topology_http_port':8780,'tailscale':{'manual_contract_verified':True,'mapping':'unused'}},request=lambda *a:copy.deepcopy(state),client_factory=Client);m.refresh_once();state['reports'][0]['report']['report_seq']=2;m.refresh_once();self.assertFalse(m.current(['tailscale'])[0]['tailscale'])
if __name__=='__main__':unittest.main()
