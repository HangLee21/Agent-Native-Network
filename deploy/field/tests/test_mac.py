"""Run: python -B check.py. Offline only, in-memory gate, no socket or serial."""
import base64, copy, json, struct, sys, threading, time, unittest, zlib
from pathlib import Path
from unittest.mock import mock_open, patch
import node_monitor,remote_execution,rhf_downlink
PLAN=[(n,m,int(k*1000)) for (n,m),k in rhf_downlink._RHF_PLAN.items()]
MAC='02:00:00:00:00:10'
DST='02:00:00:00:00:fe'
BASE={'freq':470.0,'rfch':0}
class Fake:
 def __init__(self,mac=MAC,n=16,f=470.2,datr='SF7BW125',age=130):
    self.sent=[];self.posts=[];self.lock=threading.RLock()
    self.cfg=dict(rhf_remote_receiver=True,topology_http_port=8780,
                  lora=dict(enabled=True,http_port=8780,tx_config=BASE.copy()))
    report=dict(observer_id=mac,node_number=n,observer_boot=333,report_seq=99)
    radio=dict(freq=f,datr=datr)
    self.nodes={mac:dict(boot=333,seq=100,received=time.monotonic()-age/1000,
                         lora=radio,report=report)}
    self.row=dict(pc_receive_age_ms=age,report=report,lora=radio)
    self.state=dict(schema='lora.topology.v1',reports=[self.row],
                    receiver=dict(worker_state='running',gateway_observed=True,state='receiving',
                                  route_ready=True,gateway_last_pull_age_ms=130,recent_threshold_ms=30000))
    self.cmd=dict(src=mac,dst=DST,payload_hex='6869',transport='lora')
    with patch('builtins.open',mock_open(read_data='a'*64)):
        self.down=rhf_downlink.Downlink(self,self,'dummy')
    self.down.pull(('127.0.0.1',55555))
 def sendto(self,data,addr):
    self.sent.append(data)
 def request(self,port,method,path,body=None):
    if method=='POST':
        assert path=='/api/v1/lora/command'
        self.posts.append(body)
        return dict(ok=True,command=self.down.submit(body))
    if path=='/api/v1/lora/commands':return self.down.view()
    assert path=='/api/v1/lora/topology'
    return copy.deepcopy(self.state)
 def monitor(self):
    m=node_monitor.NodeMonitor(self.cfg,request=self.request)
    m.refresh_once();assert not m.current(['lora'])[0]['lora']
    self.row['report']['report_seq']=100
    m.refresh_once()
    return m.current(['lora'])[0]['lora']
 def issue(self):
    return remote_execution.Adapters(self.cfg,request=self.request).lora(self.cmd)
 def body(self):
    return dict(operation='send',target=self.cmd['src'],dst=DST,payload_hex='6869',
                ttl_ms=10000,tx_config=BASE.copy())
class Test(unittest.TestCase):
 def test_wire(self):
    self.assertEqual(len(PLAN),11)
    self.assertEqual({k for n,m,k in PLAN},{470000,470200,470400,470600,471100,471300,471500,471700})
    for n,mac,k in PLAN:
        for f in [470.0,k/1000]:
            with self.subTest(node=n,f=f):
                x=Fake(mac,n,f)
                self.assertTrue(x.monitor())
                result=x.issue()
                self.assertEqual(result['status'],'submitted')
                self.assertEqual(x.posts,[x.body()])
                wire,=x.sent
                tx=json.loads(wire[4:])['txpk']
                self.assertEqual((tx['freq'],tx['rfch'],tx['datr'],tx['powe']),(f,0,'SF7BW125',14))
                packet=base64.b64decode(tx['data'])
                self.assertEqual(struct.unpack('<I',packet[-4:])[0],zlib.crc32(packet[:-4]) & 0xffffffff)
                self.assertEqual(rhf_downlink.LRC3.unpack(packet[:44])[6:8],(333,100))
 def test_denied(self):
    for kw in [dict(n=17),dict(mac='02:00:00:00:00:ff'),dict(f=471.1),dict(f=470.5),
               dict(f=float('nan')),dict(f='470.2'),dict(datr='SF8BW125'),dict(age=10000)]:
        with self.subTest(case=kw):
            x=Fake(**kw)
            self.assertFalse(x.monitor())
            self.assertEqual(x.issue()['status'],'rejected')
            self.assertEqual(x.posts,[])
            with self.assertRaises(ValueError):x.down.submit(x.body())
            self.assertEqual(x.sent,[])
 def test_no_api_override(self):
    x=Fake()
    for args in [dict(freq=470.2),dict(rfch=1),dict(datr='SF8BW125'),dict(powe=15)]:
        b=x.body();b['tx_config'].update(args)
        with self.assertRaises(ValueError):x.down.submit(b)
    x.cfg['lora']['tx_config']['freq']=470.2
    self.assertFalse(x.monitor())
    self.assertEqual(x.issue()['status'],'rejected')
    self.assertFalse(x.posts or x.sent)
 def test_old_mac(self):
    x=Fake('02:00:00:00:00:aa',50,470.0)
    self.assertTrue(x.monitor())
    self.assertEqual(x.issue()['status'],'submitted')
 def test_receiver_rechecks_after_probe(self):
    x=Fake();self.assertTrue(x.monitor())
    x.nodes[MAC]['lora']=dict(freq=470.4,datr='SF7BW125')
    with self.assertRaises(ValueError):x.issue()
    self.assertEqual(x.posts,[x.body()]);self.assertEqual(x.sent,[])
 def test_conflicting_reports(self):
    x=Fake();x.state['reports'].append(copy.deepcopy(x.row))
    self.assertEqual(x.issue()['status'],'rejected');self.assertFalse(x.posts or x.sent)
if __name__=='__main__':
    suite=unittest.defaultTestLoader.loadTestsFromNames(
        ['__main__','test_rhf_downlink','test_rhf_monitor','test_lora_source_evidence','test_lora_worker_complete'])
    sys.exit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
