import importlib.util
import sqlite3
import tempfile
import threading
import time
import unittest
import sys
import json
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from tools.mobile_gateway import demo_once as demo, demo_http
nodes = [f'02:00:00:00:00:{i:02x}' for i in range(1, 5)]
flows = [dict(src=nodes[0], dst=nodes[1], payload_hex='6161'), dict(src=nodes[2], dst=nodes[3], payload_hex='6262')]

class Fake:
    def __init__(self, fail=None):
        self.fail=fail; self.calls=[]; self.lock=threading.Lock()
    def call(self, mac, cmd, args, rid, timeout):
        with self.lock: self.calls.append((mac,cmd,args,rid))
        if cmd == 'info':
            return dict(ok=True,cmd='info',node_id=mac,boot_id=42,link_filter_enabled=False,tailnet_control={'lease_state':'none'})
        if cmd == 'cached_find':
            row={k:args[k] for k in ('origin','origin_boot','seq','dst','payload_hex')}
            row.update(kind='destination_received',cursor=1)
            return dict(ok=True,cmd='cached_find',node_id=mac,observer=mac,boot_id=42,source='reader_cache',gap=False,age_ms=100,records=[row],match_count=1,matches_truncated=False)
        time.sleep(.1)
        if mac == self.fail: raise TimeoutError()
        return dict(ok=True,cmd='send',origin=mac,dst=args['dst'],origin_boot=42,packet_seq=100+nodes.index(mac))

class Tests(unittest.TestCase):
    def test_overlapping_sends_and_no_database_reuse(self):
        with tempfile.TemporaryDirectory() as d:
            fake=Fake(); path=Path(d)/'run.db'
            result=demo.run(lambda:fake,path,flows)
            self.assertTrue(all(x['state']=='source_accepted' and x['destination_status']=='unconfirmed' for x in result))
            self.assertLess(max(x['start_ns'] for x in result),min(x['end_ns'] for x in result))
            self.assertEqual(len([x for x in fake.calls if x[1]=='send_manual']),2)
            self.assertEqual(len({x['request_id'] for x in result}),2)
            with self.assertRaises(FileExistsError): demo.run(lambda:fake,path,flows)
            self.assertEqual(len([x for x in fake.calls if x[1]=='send_manual']),2)
    def test_unknown_does_not_retransmit(self):
        with tempfile.TemporaryDirectory() as d:
            fake=Fake(nodes[0]); path=Path(d)/'run.db'
            result=demo.run(lambda:fake,path,flows)
            self.assertEqual([x['state'] for x in result],['unknown','source_accepted'])
            self.assertEqual(len([x for x in fake.calls if x[1]=='send_manual']),2)
            db=sqlite3.connect(path)
            self.assertEqual(db.execute("select count(*) from flows where state='unknown'").fetchone()[0],1)
            db.close()
    def test_busy_node_prevents_both_sends(self):
        class Busy(Fake):
            def call(self, mac, cmd, args, rid, timeout):
                result=super().call(mac,cmd,args,rid,timeout)
                if mac==nodes[1] and cmd=='info': result['link_filter_enabled']=True
                return result
        with tempfile.TemporaryDirectory() as d:
            fake=Busy()
            with self.assertRaises(RuntimeError): demo.run(lambda:fake,Path(d)/'run.db',flows)
            self.assertFalse(any(x[1]=='send_manual' for x in fake.calls))
    def test_rejects_shared_nodes(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError): demo.run(Fake,Path(d)/'run.db',[flows[0],flows[0]])
    def test_coordinator_tracks_one_run_and_rejects_same_id(self):
        with tempfile.TemporaryDirectory() as d:
            fake=Fake(); c=demo_http.Coordinator(d,lambda:fake)
            c.start({'request_id':'demo_123456','flows':flows})
            with self.assertRaises(ValueError): c.start({'request_id':'demo_123456','flows':flows})
            deadline=time.monotonic()+3
            while c.status('demo_123456')['state']=='running' and time.monotonic()<deadline: time.sleep(.01)
            self.assertEqual(c.status('demo_123456')['state'],'completed')
            deadline=time.monotonic()+3
            while any(f['destination_status']=='collecting' for f in c.status('demo_123456')['flows']) and time.monotonic()<deadline: time.sleep(.01)
            self.assertTrue(all(f['destination_status']=='observed' for f in c.status('demo_123456')['flows']))
            self.assertTrue(all(type(f['destination_evidence'].get('observed_at_ms')) is int for f in c.status('demo_123456')['flows']))
            with self.assertRaises(ValueError): c.start({'request_id':'demo_123456','flows':flows})
            recovered=demo_http.Coordinator(d,lambda:fake).status('demo_123456')
            self.assertEqual(recovered['state'],'completed')
            self.assertEqual([f['destination_status'] for f in recovered['flows']],['observed','observed'])
    def test_restart_with_reserved_operation_stays_unknown(self):
        with tempfile.TemporaryDirectory() as d:
            db=sqlite3.connect(Path(d)/'demo_pending.sqlite')
            db.execute('CREATE TABLE flows (request_id TEXT, src TEXT, dst TEXT, payload_sha256 TEXT, state TEXT, result TEXT)')
            for i,flow in enumerate(flows):
                db.execute('INSERT INTO flows VALUES (?,?,?,?,?,?)',(f'flow_req_{i}',flow['src'],flow['dst'],'a'*64,'dispatch_reserved',None))
            db.commit();db.close()
            c=demo_http.Coordinator(d,Fake)
            status=c.status('demo_pending')
            self.assertEqual(status['state'],'unknown_after_restart')
            self.assertTrue(all(f['state']=='unknown' for f in status['flows']))
    def test_bad_receipt_remains_unconfirmed_and_does_not_block_other(self):
        class Mismatch(Fake):
            def call(self,mac,cmd,args,rid,timeout):
                result=super().call(mac,cmd,args,rid,timeout)
                if cmd=='cached_find' and mac==nodes[1]: result['records'][0]['seq']+=1
                return result
        with tempfile.TemporaryDirectory() as d:
            fake=Mismatch(); c=demo_http.Coordinator(d,lambda:fake,receipt_budget=.15,receipt_interval=.02)
            c.start({'request_id':'demo_bad01','flows':flows})
            deadline=time.monotonic()+3
            while time.monotonic()<deadline:
                state=c.status('demo_bad01')
                if len(state['flows'])==2 and all(f['destination_status']!='collecting' for f in state['flows']): break
                time.sleep(.01)
            self.assertEqual([x['destination_status'] for x in state['flows']],['unconfirmed','observed'])
            self.assertEqual(len([x for x in fake.calls if x[1]=='send_manual']),2)
    def test_stale_or_wrong_boot_never_confirmed(self):
        class Stale(Fake):
            def call(self,mac,cmd,args,rid,timeout):
                result=super().call(mac,cmd,args,rid,timeout)
                if cmd=='cached_find':
                    if mac==nodes[1]: result['age_ms']=30001
                    else: result['boot_id']=43
                return result
        with tempfile.TemporaryDirectory() as d:
            c=demo_http.Coordinator(d,lambda:Stale(),receipt_budget=.12,receipt_interval=.02)
            c.start({'request_id':'demo_stale01','flows':flows}); deadline=time.monotonic()+3
            while time.monotonic()<deadline:
                state=c.status('demo_stale01')
                if len(state['flows'])==2 and all(f['destination_status']!='collecting' for f in state['flows']): break
                time.sleep(.01)
            self.assertEqual([f['destination_status'] for f in state['flows']],['unconfirmed','unconfirmed'])
    def test_historical_gap_is_not_labeled_packet_loss(self):
        class History(Fake):
            def call(self,mac,cmd,args,rid,timeout):
                result=super().call(mac,cmd,args,rid,timeout)
                if cmd=='cached_find':
                    result.update(gap=True,records=[],match_count=0,matches_truncated=False)
                return result
        with tempfile.TemporaryDirectory() as d:
            c=demo_http.Coordinator(d,lambda:History(),receipt_budget=.12,receipt_interval=.02)
            c.start({'request_id':'demo_gap001','flows':flows}); deadline=time.monotonic()+3
            while time.monotonic()<deadline:
                state=c.status('demo_gap001')
                if len(state['flows'])==2 and all(f['destination_status']!='collecting' for f in state['flows']): break
                time.sleep(.01)
            self.assertTrue(all(f['destination_reason']=='history_or_capture_gap_unknown' for f in state['flows']))
            self.assertTrue(all(f['destination_status']=='unconfirmed' for f in state['flows']))
    def test_http_loopback_contract(self):
        with tempfile.TemporaryDirectory() as d:
            coordinator=demo_http.Coordinator(d,lambda:Fake())
            server=ThreadingHTTPServer(('127.0.0.1',0),demo_http.make_handler(coordinator))
            thread=threading.Thread(target=server.serve_forever); thread.start()
            try:
                url='http://127.0.0.1:%d/api/v1/demo/dual-once' % server.server_port
                body=json.dumps({'request_id':'http_123456','flows':flows}).encode()
                req=urllib.request.Request(url,body,{'Content-Type':'application/json'},method='POST')
                try:
                    with urllib.request.urlopen(req,timeout=5) as response:
                        self.assertEqual(response.status,202)
                except urllib.error.URLError as exc:
                    if isinstance(exc.reason, PermissionError): self.skipTest('sandbox denied loopback connection')
                    raise
                deadline=time.monotonic()+3
                while coordinator.status('http_123456')['state']=='running' and time.monotonic()<deadline: time.sleep(.01)
                with urllib.request.urlopen(url+'/http_123456',timeout=5) as response: result=json.load(response)
                self.assertEqual(result['state'],'completed')
                self.assertEqual(len(result['flows']),2)
            finally:
                server.shutdown(); server.server_close(); thread.join()

if __name__ == '__main__': unittest.main()
