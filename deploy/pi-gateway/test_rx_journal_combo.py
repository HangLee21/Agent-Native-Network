"""Simulated fixed SSH wire + target read-only journal + cloud worker."""
import copy
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from rx_journal_find import read_rx_journal
from tailnet_client import TailnetClient
from remote_execution import Adapters
from remote_worker import Worker, Cloud
from test_remote_control import A,B,COMMAND,IDENTITY,FakeCloud,FakeMonitor

SRC={'origin':A,'origin_boot':7,'seq':8,'dst':B,'payload_hex':'6162'}
ROW={'type':'event','session':'a'*32,'ordinal':10,'received_unix_ms':123456,
     'event':{'schema':'mid.serial.v1','event':'rx_local','node_id':B,'boot_id':9,**SRC}}

class CloudHandler(BaseHTTPRequestHandler):
    def log_message(self,*_):pass
    def do_POST(self):
        body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if '/poll?' in self.path:
            value={'command':dict(COMMAND,claim_id='a'*64)}
        else:
            self.server.reports.append(body)
            value={'request_id':COMMAND['request_id'],'state':body['state']}
        raw=json.dumps(value).encode();self.send_response(200);self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)

class Combo(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.base=Path(self.tmp.name);self.journal=self.base/'packet_events.v1.jsonl'
        self.journal.write_text(json.dumps(ROW)+'\n',encoding='utf-8')
        self.wire=[]
        self.mapping=self.base/'nodes.json'
        self.mapping.write_text(json.dumps({'schema':'network.tailnet.v1','nodes':{A:'fake-a',B:'fake-b'}}))
    def request(self, **changes):
        args={'boot_id':9,**SRC,'session':None};args.update(changes)
        return {'cmd':'rx_journal_find','request_id':'find_1234','expected_mac':B,'args':args}
    def runner(self,argv,**kw):
        q=json.loads(kw['input']);self.wire.append(q['cmd'])
        if q['cmd']=='rx_journal_find':out=read_rx_journal(q,_path=str(self.journal))
        elif q['cmd']=='info':out={'ok':True,'reply':{'ok':True,'cmd':'info','node_id':q['expected_mac'],'boot_id':9}}
        elif q['cmd']=='send_manual':out={'ok':True,'reply':{'ok':True,'cmd':'send','node_id':A,'origin':A,'dst':B,'origin_boot':7,'packet_seq':8}}
        elif q['cmd']=='cached_find':out={'ok':True,'reply':{'ok':True,'cmd':'cached_find','node_id':B,'observer':B,'boot_id':9,'source':'reader_cache','age_ms':1,'records':[],'gap':True}}
        else:raise AssertionError('unexpected command')
        return SimpleNamespace(returncode=0,stdout=json.dumps(out).encode(),stderr=b'')
    def test_target_lookup_validation(self):
        r=read_rx_journal(self.request(),_path=str(self.journal))
        self.assertTrue(r['ok']);self.assertEqual(r['reply']['evidence']['kind'],'rx_local')
        self.assertEqual(r['reply']['coverage'],'unknown')
        self.assertFalse(read_rx_journal(self.request(session='b'*32),_path=str(self.journal))['ok'])
        self.assertFalse(read_rx_journal(self.request(boot_id=10),_path=str(self.journal))['ok'])
        q=self.request();q['args']['path']='other'
        self.assertFalse(read_rx_journal(q,_path=str(self.journal))['ok'])
        self.assertIsNone(read_rx_journal(self.request(payload_hex='00'),_path=str(self.journal))['reply']['evidence'])
    def test_fixed_target_cli_with_isolated_home(self):
        home=self.base/'home';logs=home/'eora'/'logs';logs.mkdir(parents=True)
        (logs/'packet_events.v1.jsonl').write_text(json.dumps(ROW)+'\n',encoding='utf-8')
        env=os.environ.copy();env.update(HOME=str(home),USERPROFILE=str(home),PYTHONDONTWRITEBYTECODE='1')
        target=Path(__file__).resolve().parent/'target_cli'/'tailnet_control.py'
        p=subprocess.run([sys.executable,'-B',str(target)],input=json.dumps(self.request()).encode(),env=env,capture_output=True,timeout=5)
        self.assertEqual(p.returncode,0,p.stderr.decode(errors='replace'))
        reply=json.loads(p.stdout)
        self.assertTrue(reply['ok']);self.assertEqual(reply['reply']['evidence']['seq'],8)
    def test_worker_source_then_board_received_with_real_client_wire(self):
        client=TailnetClient(self.mapping,runner=self.runner)
        factory=lambda _:client
        a=Adapters({'tailscale':{'mapping':str(self.mapping),'manual_contract_verified':True,'rx_journal_enabled':True}},tailnet_factory=factory)
        cloud=FakeCloud(COMMAND);cloud.fail_result_once=False
        w=Worker(self.base,IDENTITY,['tailscale'],cloud,a,FakeMonitor())
        try:
            w.step();w.step();w.step()
            w.db.execute("UPDATE work SET due=0 WHERE stage='observe'")
            w.step();w.step()
            self.assertEqual([x['state'] for x in cloud.reports],['submitted','board_received'])
            receipt=cloud.reports[-1]['receipt']
            self.assertEqual(receipt,dict(SRC,schema='network.board_rx.v1',observer=B,observer_boot=9,kind='rx_local',source='packet_events_journal'))
            self.assertIsNone(cloud.reports[-1]['source'])
            stored=json.loads(w.db.execute('SELECT evidence FROM rx_journal_evidence').fetchone()[0])
            self.assertEqual(stored['ordinal'],10)
            self.assertEqual(self.wire.count('send_manual'),1)
        finally:w.close()
    def test_empty_and_partial_are_not_receipt(self):
        row=copy.deepcopy(ROW);row['event']['seq']=20
        self.journal.write_text(json.dumps(row)+'\n{incomplete',encoding='utf-8')
        result=read_rx_journal(self.request(),_path=str(self.journal))
        self.assertTrue(result['ok']);self.assertTrue(result['reply']['partial_or_invalid'])
        self.assertIsNone(result['reply']['evidence'])

    def test_lost_board_result_ack_only_reposts_result(self):
        class LostBoard(FakeCloud):
            def __init__(self):super().__init__(COMMAND);self.fail_result_once=False;self.lost=False
            def post(self,path,body,timeout=8):
                if body.get('state')=='board_received' and not self.lost:
                    self.lost=True;self.reports.append(body.copy());raise OSError('lost result ack')
                return super().post(path,body,timeout)
        client=TailnetClient(self.mapping,runner=self.runner)
        a=Adapters({'tailscale':{'mapping':str(self.mapping),'manual_contract_verified':True,'rx_journal_enabled':True}},tailnet_factory=lambda _:client)
        cloud=LostBoard();w=Worker(self.base,IDENTITY,['tailscale'],cloud,a,FakeMonitor())
        try:
            w.step();w.step();w.step();w.db.execute("UPDATE work SET due=0 WHERE stage='observe'");w.step()
            with self.assertRaises(OSError):w.step()
            w.step()
            self.assertEqual([r['state'] for r in cloud.reports],['submitted','board_received','board_received'])
            self.assertEqual(self.wire.count('send_manual'),1)
            self.assertEqual(self.wire.count('rx_journal_find'),1)
        finally:w.close()

    def test_http_mock_board_received_contract(self):
        server=ThreadingHTTPServer(('127.0.0.1',0),CloudHandler);server.reports=[]
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        client=TailnetClient(self.mapping,runner=self.runner)
        a=Adapters({'tailscale':{'mapping':str(self.mapping),'manual_contract_verified':True,'rx_journal_enabled':True}},tailnet_factory=lambda _:client)
        w=Worker(self.base,IDENTITY,['tailscale'],Cloud('http://127.0.0.1:%d'%server.server_port,''),a,FakeMonitor())
        try:
            w.step();w.step();w.step();w.db.execute("UPDATE work SET due=0 WHERE stage='observe'");w.step();w.step()
            self.assertEqual([r['state'] for r in server.reports],['submitted','board_received'])
            self.assertEqual(server.reports[-1]['receipt']['schema'],'network.board_rx.v1')
            self.assertEqual(self.wire.count('send_manual'),1)
        finally:w.close();server.shutdown();server.server_close();thread.join(5)

    def test_mismatched_journal_payload_stays_unknown(self):
        row=copy.deepcopy(ROW);row['event']['payload_hex']='ffff'
        self.journal.write_text(json.dumps(row)+'\n',encoding='utf-8')
        client=TailnetClient(self.mapping,runner=self.runner)
        a=Adapters({'tailscale':{'mapping':str(self.mapping),'manual_contract_verified':True,'rx_journal_enabled':True}},tailnet_factory=lambda _:client)
        cloud=FakeCloud(COMMAND);cloud.fail_result_once=False
        w=Worker(self.base,IDENTITY,['tailscale'],cloud,a,FakeMonitor())
        try:
            w.step();w.step();w.step()
            w.db.execute("UPDATE work SET due=0,observe_deadline=0 WHERE stage='observe'");w.step();w.step()
            self.assertEqual(cloud.reports[-1]['state'],'unknown')
            self.assertEqual(w.db.execute('SELECT COUNT(*) FROM rx_journal_evidence').fetchone()[0],0)
        finally:w.close()

if __name__=='__main__':unittest.main()
