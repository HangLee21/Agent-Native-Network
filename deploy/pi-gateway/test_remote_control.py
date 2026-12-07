"""Mock control adapter, durable dispatch, and cloud protocol regression."""
import json
import base64
from pathlib import Path
import socket
import struct
import tempfile
import threading
import time
import unittest
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from remote_execution import Adapters, ExecutionStore, node_inventory, validate
from remote_worker import Worker, Cloud
from node_monitor import NodeMonitor
import topology_server

A='02:00:00:00:00:01'; B='02:00:00:00:00:02'
COMMAND={'request_id':'test-1','site_id':'lab_01','gateway_id':'gateway-1',
         'transport':'tailscale','src':A,'dst':B,'payload_hex':'6162'}
IDENTITY={'site_id':'lab_01','gateway_id':'gateway-1','gateway_token':'x'*43}

class FakeTailnet:
    nodes={A:'one',B:'two'}
    calls=[]
    def __init__(self,_):pass
    def call(self,mac,cmd,args,rid,timeout=None):
        self.calls.append((mac,cmd,args,rid))
        if cmd=='send_manual':return {'ok':True,'cmd':'send','node_id':A,'origin':A,'dst':B,'origin_boot':7,'packet_seq':8}
        if cmd=='info':return {'ok':True,'cmd':'info','node_id':B,'boot_id':9}
        return {'source':'reader_cache','observer':B,'boot_id':9,'age_ms':2,'records':[{'cursor':3,'kind':'destination_received',
                 'origin':A,'origin_boot':7,'seq':8,'dst':B,'payload_hex':'6162'}]}

class FakeCloud:
    def __init__(self,command):self.command=command;self.reports=[];self.fail_result_once=True
    def post(self,path,body,timeout=8):
        if path.split('?')[0].endswith('/poll'):
            assert timeout > 20
            c=self.command;self.command=None
            return {'command':dict(c,claim_id='a'*64) if c else None}
        self.reports.append(body.copy())
        if self.fail_result_once:
            self.fail_result_once=False
            raise OSError('lost acknowledgement')
        return {'request_id':COMMAND['request_id'],'state':body['state']}

class ContractHandler(BaseHTTPRequestHandler):
    def log_message(self,*_):pass
    def do_POST(self):
        data=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        assert self.headers['Authorization']=='Bearer '+IDENTITY['gateway_token']
        if self.path.split('?')[0].endswith('/poll'):
            assert self.path.endswith('?wait_ms=20000')
            assert data=={'site_id':'lab_01','capabilities':['tailscale'],'nodes':FakeMonitor().current(['tailscale'])}
            response={'command':dict(COMMAND,claim_id='a'*64)}
        else:
            assert set(data)=={'site_id','gateway_id','claim_id','state','detail','source','receipt'}
            self.server.reports.append(data)
            response={'request_id':'test-1','state':data['state']}
        raw=json.dumps(response).encode();self.send_response(200)
        self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)

class FakeMonitor:
    def current(self,modes):
        return [{'mac':A,'node_number':1,'observed_age_ms':1,'observer_boot':7,'report_seq':2,'lora':False,'tailscale':True},
                {'mac':B,'node_number':2,'observed_age_ms':1,'observer_boot':9,'report_seq':2,'lora':False,'tailscale':True}]
    def can_execute(self,command,modes):return command['transport'] in modes

class RemoteTests(unittest.TestCase):
    def setUp(self):FakeTailnet.calls=[]
    def test_dynamic_inventory_uses_observed_mac_not_number(self):
        rows=[{'report':{'observer_id':'02:00:00:00:00:%02x'%i,'node_number':i,'observer_boot':7,'report_seq':2},'pc_receive_age_ms':20} for i in range(1,21)]
        snapshot={'schema':'lora.topology.v1','receiver':{'worker_state':'running','gateway_observed':True,'route_ready':True},'reports':rows}
        health={'02:00:00:00:00:06':{'ready':True,'boot_id':7,'health_age_ms':10}}
        verified={row['report']['observer_id']:True for row in rows}
        result=node_inventory(snapshot,['lora','tailscale'],health,verified=verified)
        self.assertEqual(len(result),20)
        self.assertEqual(result[5]['node_number'],6);self.assertTrue(result[5]['tailscale'])
        self.assertFalse(result[19]['tailscale']);self.assertTrue(result[19]['lora'])
        rows[19]['pc_receive_age_ms']=15000
        self.assertFalse(node_inventory(snapshot,['lora'],{},verified=verified)[19]['lora'])
        self.assertFalse(node_inventory(snapshot,['tailscale'],health,30000,verified)[5]['tailscale'])
        rows[19]['report']['node_number']=6
        self.assertEqual(len(node_inventory(snapshot,['lora'],{},verified=verified)),18)

    def test_monitor_requires_live_verified_info_and_expires(self):
        class Clock:
            value=10
            def __call__(self):return self.value
        clock=Clock()
        class Live:
            nodes={A:'node-a',B:'node-b'}
            def __init__(self,_):pass
            def call(self,mac,cmd,args,rid,timeout=None):
                if mac==B:raise OSError('offline')
                return {'ok':True,'cmd':'info','node_id':A,'boot_id':7,'mode':'active','radio':True,
                        'link_mode_active':'espnow','stopping':False,'link_filter_enabled':False,
                        'tailnet_control':{'lease_state':'none'}}
        snapshot={'schema':'lora.topology.v1','receiver':{'worker_state':'running','gateway_observed':True,'route_ready':True},
                  'reports':[{'report':{'observer_id':A,'node_number':6,'observer_boot':7,'report_seq':1},'pc_receive_age_ms':20},
                             {'report':{'observer_id':B,'node_number':20,'observer_boot':9,'report_seq':1},'pc_receive_age_ms':20}]}
        monitor=NodeMonitor({'topology_http_port':8780,'tailscale':{'mapping':'fake','manual_contract_verified':True}},
                            request=lambda *_:snapshot,client_factory=Live,clock=clock)
        monitor.refresh_once();result=monitor.current(['lora','tailscale'])
        self.assertFalse(result[0]['tailscale'])
        snapshot['reports'][0]['report']['report_seq']=2;snapshot['reports'][1]['report']['report_seq']=2
        monitor.refresh_once();result=monitor.current(['lora','tailscale'])
        self.assertTrue(result[0]['tailscale']);self.assertFalse(result[1]['tailscale'])
        self.assertTrue(monitor.can_execute(COMMAND,['tailscale']))
        clock.value=41;monitor.refresh_once();result=monitor.current(['lora','tailscale'])
        self.assertFalse(result[0]['tailscale']);self.assertFalse(result[0]['lora'])
        self.assertFalse(monitor.can_execute(COMMAND,['tailscale']))
        self.assertGreater(result[0]['observed_age_ms'],30000)
        snapshot['reports'][0]['report']['report_seq']=3
        clock.value=42;monitor.refresh_once();self.assertTrue(monitor.current(['lora','tailscale'])[0]['tailscale'])
        snapshot['reports'][0]['report']['observer_boot']=8
        clock.value=43;monitor.refresh_once()
        self.assertFalse(monitor.current(['lora','tailscale'])[0]['lora'])
        snapshot['reports'][0]['report']['report_seq']=4
        clock.value=44;monitor.refresh_once()
        self.assertTrue(monitor.current(['lora'])[0]['lora'])
        snapshot['reports'][0]['report']['observer_boot']=7
        clock.value=45;monitor.refresh_once()
        self.assertFalse(monitor.current(['lora'])[0]['lora'])
        snapshot['reports'][0]['report']['observer_boot']=8
        snapshot['reports'][0]['report']['report_seq']=5
        clock.value=46;monitor.refresh_once()
        self.assertFalse(monitor.current(['lora'])[0]['lora'])
        # A dead/stopped sampling worker cannot keep a frozen node controllable.
        monitor2=NodeMonitor({'topology_http_port':8780,'tailscale':{'mapping':'fake','manual_contract_verified':True}},
                             request=lambda *_:snapshot,client_factory=Live,clock=clock)
        monitor2.refresh_once();snapshot['reports'][0]['report']['report_seq']=6
        clock.value=47;monitor2.refresh_once()
        self.assertTrue(monitor2.current(['lora'])[0]['lora'])
        monitor2.stop.set();clock.value=78
        self.assertFalse(monitor2.current(['lora'])[0]['lora'])
    def test_tailscale_once_receipt_and_unknown_after_interruption(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'state.sqlite';adapters=Adapters({'tailscale':{'mapping':'fake'}},tailnet_factory=FakeTailnet)
            store=ExecutionStore(p);validate(COMMAND,'lab_01','gateway-1')
            result=store.execute(COMMAND,adapters);self.assertEqual(result['status'],'source_accepted')
            self.assertEqual(store.execute(COMMAND,adapters),result)
            self.assertEqual(len(FakeTailnet.calls),1)
            self.assertEqual(adapters.destination_receipt(COMMAND,result)['observer_boot'],9)
            changed=dict(COMMAND,payload_hex='cc')
            with self.assertRaises(ValueError):store.execute(changed,adapters)
            store.db.execute("UPDATE remote_execution SET status='dispatching',result='{}'")
            store.close();store=ExecutionStore(p);store.recover_inflight()
            self.assertEqual(store.execute(COMMAND,adapters)['status'],'unknown')
            self.assertEqual(len([c for c in FakeTailnet.calls if c[1]=='send_manual']),1)
            store.close()

    def test_lora_requires_real_downlink_and_preserves_unknown(self):
        calls=[]
        def disabled(port,method,path,body=None):
            calls.append((method,path));raise RuntimeError('404 receive-only')
        cmd=dict(COMMAND,transport='lora')
        wrong=Adapters({'topology_http_port':8781,'lora':{'enabled':True,'http_port':8780,'tx_config':{'freq':470.5,'rfch':0}}},request=disabled)
        self.assertEqual(wrong(cmd)['reason'],'explicit_lora_settings_required')
        self.assertEqual(calls,[])
        a=Adapters({'topology_http_port':8780,'lora':{'enabled':True,'http_port':8780,'tx_config':{'freq':470.5,'rfch':0}}},request=disabled)
        self.assertEqual(a(cmd)['reason'],'downlink_receiver_unavailable')
        self.assertFalse(any(method=='POST' for method,_ in calls))
        def local(port,method,path,body=None):
            calls.append((method,path))
            if path.endswith('/commands'):return {'schema':'lora.commands.v1'}
            if path.endswith('/topology'):return {'receiver':{'worker_state':'running','gateway_observed':True,'route_ready':True},
                  'reports':[{'report':{'observer_id':A},'pc_receive_age_ms':1}]}
            raise TimeoutError('after send unknown')
        a=Adapters({'topology_http_port':8780,'lora':{'enabled':True,'http_port':8780,'tx_config':{'freq':470.5,'rfch':0}}},request=local)
        self.assertEqual(a.execute(cmd,pre_dispatch=lambda:False)['reason'],'node_capability_or_identity_stale')
        self.assertFalse(any(method=='POST' for method,_ in calls))
        with tempfile.TemporaryDirectory() as td:
            s=ExecutionStore(Path(td)/'state');self.assertEqual(s.execute(cmd,a)['status'],'unknown')
            self.assertEqual(s.execute(cmd,a)['status'],'unknown');s.close()
        self.assertEqual(len([x for x in calls if x[0]=='POST']),1)

    def test_lora_preflight_delay_rechecks_before_post(self):
        class Clock:
            value=10
            def __call__(self):return self.value
        clock=Clock();calls=[]
        snapshot={'schema':'lora.topology.v1','receiver':{'worker_state':'running','gateway_observed':True,'route_ready':True},
            'reports':[{'report':{'observer_id':A,'node_number':6,'observer_boot':7,'report_seq':1},'pc_receive_age_ms':1000},
                       {'report':{'observer_id':B,'node_number':20,'observer_boot':9,'report_seq':1},'pc_receive_age_ms':1000}]}
        def local(port,method,path,body=None):
            calls.append((method,path))
            if path.endswith('/commands'):return {'schema':'lora.commands.v1'}
            if path.endswith('/topology'):
                clock.value+=10
                return snapshot
            raise AssertionError('POST must not occur')
        config={'topology_http_port':8780,'lora':{'enabled':True,'http_port':8780,'tx_config':{'freq':470.5,'rfch':0}}}
        monitor=NodeMonitor(config,request=lambda *_:snapshot,clock=clock)
        monitor.refresh_once()
        for row in snapshot['reports']:row['report']['report_seq']=2
        monitor.refresh_once()
        self.assertTrue(monitor.can_execute(dict(COMMAND,transport='lora'),['lora']))
        adapter=Adapters(config,request=local)
        result=adapter.execute(dict(COMMAND,transport='lora'),pre_dispatch=lambda:monitor.can_execute(dict(COMMAND,transport='lora'),['lora']))
        self.assertEqual(result['reason'],'node_capability_or_identity_stale')
        self.assertFalse(any(method=='POST' for method,_ in calls))

    def test_claim_result_ack_loss_and_exact_receipt(self):
        with tempfile.TemporaryDirectory() as td:
            cloud=FakeCloud(COMMAND);a=Adapters({'tailscale':{'mapping':'fake','manual_contract_verified':True}},tailnet_factory=FakeTailnet)
            w=Worker(Path(td),IDENTITY,['tailscale'],cloud,a,FakeMonitor())
            w.step();w.step()
            with self.assertRaises(OSError):w.step()
            w.close();w=Worker(Path(td),IDENTITY,['tailscale'],cloud,a,FakeMonitor())
            w.step();w.db.execute("UPDATE work SET due=0 WHERE stage='observe'")
            w.step();w.step()
            self.assertEqual([x['state'] for x in cloud.reports],['submitted','submitted','received'])
            self.assertEqual(cloud.reports[-1]['receipt']['origin_boot'],7)
            self.assertEqual(len([x for x in FakeTailnet.calls if x[1]=='send_manual']),1)
            self.assertEqual(w.db.execute('SELECT stage FROM work').fetchone()[0],'done')
            w.close()

    def test_restart_after_claim_never_starts_device(self):
        with tempfile.TemporaryDirectory() as td:
            cloud=FakeCloud(COMMAND);cloud.fail_result_once=False
            a=Adapters({'tailscale':{'mapping':'fake','manual_contract_verified':True}},tailnet_factory=FakeTailnet)
            w=Worker(Path(td),IDENTITY,['tailscale'],cloud,a,FakeMonitor())
            w.step();w.close()
            w=Worker(Path(td),IDENTITY,['tailscale'],cloud,a,FakeMonitor())
            w.step();w.close()
            self.assertEqual(cloud.reports[0]['state'],'unknown')
            self.assertEqual(FakeTailnet.calls,[])

    def test_claim_then_stale_recheck_rejects_before_device(self):
        class Stale(FakeMonitor):
            def can_execute(self,command,modes):return False
        with tempfile.TemporaryDirectory() as td:
            cloud=FakeCloud(COMMAND);cloud.fail_result_once=False
            a=Adapters({'tailscale':{'mapping':'fake','manual_contract_verified':True}},tailnet_factory=FakeTailnet)
            w=Worker(Path(td),IDENTITY,['tailscale'],cloud,a,Stale())
            w.step();w.step();w.step();w.close()
            self.assertEqual(cloud.reports[0]['state'],'failed')
            self.assertEqual(cloud.reports[0]['detail'],'node_capability_or_identity_stale')
            self.assertEqual(FakeTailnet.calls,[])

    def test_probe_delay_expiry_or_changed_identity_never_sends(self):
        for case in ('source_expires','destination_expires','source_boot_changes','destination_boot_changes','source_becomes_unready'):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as td:
                class Clock:
                    value=10
                    def __call__(self):return self.value
                clock=Clock();writes=[];armed={'value':False}
                snapshot={'schema':'lora.topology.v1','receiver':{'worker_state':'running','gateway_observed':True,'route_ready':True},
                    'reports':[{'report':{'observer_id':A,'node_number':6,'observer_boot':7,'report_seq':1},
                                'pc_receive_age_ms':25000 if case=='source_expires' else 10},
                               {'report':{'observer_id':B,'node_number':20,'observer_boot':9,'report_seq':1},
                                'pc_receive_age_ms':25000 if case=='destination_expires' else 10}]}
                class Live:
                    nodes={A:'a',B:'b'}
                    def __init__(self,_):pass
                    def call(self,mac,cmd,args,rid,timeout=None):
                        if cmd=='send_manual':writes.append(rid);raise AssertionError('must not send')
                        boot=7 if mac==A else 9
                        if armed['value'] and mac==A:
                            armed['value']=False
                            if case.endswith('expires'):clock.value+=6
                            else:
                                changed=A if case.startswith('source') else B
                                with monitor.lock:
                                    if case=='source_becomes_unready':monitor.health[A]['ready']=False
                                    else:
                                        index=0 if changed==A else 1
                                        monitor.snapshot['reports'][index]['report']['observer_boot']+=1
                                        monitor.tracker[changed]['boot']+=1
                        return {'ok':True,'cmd':'info','node_id':mac,'boot_id':boot,'mode':'active','radio':True,
                                'link_mode_active':'espnow','stopping':False,'link_filter_enabled':False,
                                'tailnet_control':{'lease_state':'none'}}
                config={'topology_http_port':8780,'tailscale':{'mapping':'fake','manual_contract_verified':True}}
                monitor=NodeMonitor(config,request=lambda *_:snapshot,client_factory=Live,clock=clock)
                monitor.refresh_once()
                for row in snapshot['reports']:row['report']['report_seq']=2
                monitor.refresh_once()
                self.assertTrue(monitor.can_execute(COMMAND,['tailscale']))
                adapters=Adapters(config,tailnet_factory=Live)
                cloud=FakeCloud(COMMAND);cloud.fail_result_once=False
                worker=Worker(Path(td),IDENTITY,['tailscale'],cloud,adapters,monitor)
                try:
                    worker.step();armed['value']=True;worker.step();worker.step()
                    self.assertEqual(cloud.reports[0]['state'],'failed')
                    self.assertEqual(cloud.reports[0]['detail'],'node_capability_or_identity_stale')
                    self.assertEqual(writes,[])
                finally:worker.close()

    def test_real_http_claim_source_then_receipt(self):
        server=ThreadingHTTPServer(('127.0.0.1',0),ContractHandler);server.reports=[]
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            with tempfile.TemporaryDirectory() as td:
                cloud=Cloud('http://127.0.0.1:%d'%server.server_port,IDENTITY['gateway_token'])
                a=Adapters({'tailscale':{'mapping':'fake','manual_contract_verified':True}},tailnet_factory=FakeTailnet)
                w=Worker(Path(td),IDENTITY,['tailscale'],cloud,a,FakeMonitor())
                try:
                    w.step();w.step();w.step()
                    w.db.execute("UPDATE work SET due=0 WHERE stage='observe'")
                    w.step();w.step()
                finally:w.close()
                self.assertEqual([r['state'] for r in server.reports],['submitted','received'])
                self.assertEqual(server.reports[0]['source']['seq'],8)
                self.assertIsNone(server.reports[1]['source'])
                self.assertEqual(server.reports[1]['receipt']['seq'],8)
        finally:
            server.shutdown();server.server_close();thread.join(5)

    def test_lora_udp_transport_and_rejected_gateway_feedback(self):
        probe=socket.socket(socket.AF_INET,socket.SOCK_DGRAM);probe.bind(('127.0.0.1',0))
        udp=probe.getsockname()[1];probe.close()
        top=topology_server.Topology();stop=threading.Event()
        http=ThreadingHTTPServer(('127.0.0.1',0),topology_server.handler_for(top))
        h=threading.Thread(target=http.serve_forever,daemon=True);h.start()
        t=threading.Thread(target=topology_server.supervise_udp,args=(top,udp,stop),daemon=True);t.start()
        gateway=socket.socket(socket.AF_INET,socket.SOCK_DGRAM);gateway.settimeout(3)
        try:
            deadline=time.monotonic()+5
            while top.worker_state!='running' and time.monotonic()<deadline:time.sleep(.02)
            self.assertEqual(top.worker_state,'running')
            eui=bytes.fromhex('0102030405060708')
            gateway.sendto(b'\x02\x01\x02\x02'+eui,('127.0.0.1',udp))
            self.assertEqual(gateway.recv(64),b'\x02\x01\x02\x04')
            raw=bytearray(48);raw[:8]=b'LRN1'+bytes([44,20,0,0]);raw[8:14]=bytes.fromhex('020000000001')
            struct.pack_into('<IIQ',raw,14,7,1,100);raw[35]=1;struct.pack_into('<I',raw,36,10000)
            struct.pack_into('<I',raw,44,zlib.crc32(raw[:44]))
            body=json.dumps({'rxpk':[{'data':base64.b64encode(raw).decode()}]}).encode()
            gateway.sendto(b'\x02\x03\x04\x00'+eui+body,('127.0.0.1',udp))
            self.assertEqual(gateway.recv(64),b'\x02\x03\x04\x01')
            deadline=time.monotonic()+3
            while top.lrn1<1 and time.monotonic()<deadline:time.sleep(.02)
            a=Adapters({'topology_http_port':http.server_port,'lora':{'enabled':True,'http_port':http.server_port,'tx_config':{'freq':470.5,'rfch':0}}})
            result=a(dict(COMMAND,transport='lora'))
            self.assertEqual(result['status'],'submitted')
            packet=gateway.recv(2048);self.assertEqual(packet[3],3)
            tx=json.loads(packet[4:])['txpk'];self.assertEqual((tx['freq'],tx['rfch']),(470.5,0))
            gateway.sendto(b'\x02'+packet[1:3]+b'\x05'+eui+json.dumps({'txpk_ack':{'error':'TX_FREQ'}}).encode(),('127.0.0.1',udp))
            deadline=time.monotonic()+3;feedback=''
            while time.monotonic()<deadline:
                feedback=a.lora_feedback(result)
                if 'TX_FREQ' in feedback:break
                time.sleep(.02)
            self.assertIn('gateway_rejected:TX_FREQ',feedback)
        finally:
            gateway.close();stop.set();http.shutdown();http.server_close();t.join(4);h.join(4)

if __name__=='__main__':unittest.main()
