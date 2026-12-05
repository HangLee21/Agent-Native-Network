import importlib.util
import json
import sqlite3
import shutil
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from tools.mobile_gateway import phase_demo, demo_http

core=Path(__file__).resolve().parent/'fixtures/m077_legacy_controller.py'
spec=importlib.util.spec_from_file_location('legacy_core',core); legacy=importlib.util.module_from_spec(spec); spec.loader.exec_module(legacy)
macs=[f'02:00:00:00:00:{i:02x}' for i in range(1,5)]
body={'request_id':'demo-phase-001','bindings':dict(zip('ABCD',macs)),'payload_hex':'6162','interval_ms':1000,'phase_wait_ms':1000,'active_duration_ms':1000}

class Board:
    def __init__(self,mac): self.mac=mac; self.enabled=False; self.seq=0; self.edges=[]
    def exchange(self,cmd):
        name=cmd['cmd']
        if name=='info': return dict(ok=True,cmd='info',node_id=self.mac,boot_id=42,link_filter_enabled=self.enabled)
        if name=='link_filter':
            self.enabled=not cmd.get('clear',False)
            self.edges.append(cmd.get('allow',[]))
            return dict(ok=True,cmd='link_filter',node_id=self.mac,link_filter_enabled=self.enabled)
        if name=='send':
            time.sleep(.04);self.seq+=1
            return dict(ok=True,cmd='send',node_id=self.mac,origin=self.mac,origin_boot=42,dst=cmd['dst'],packet_seq=self.seq)
        raise ValueError(name)

class Client:
    def __init__(self,controllers,fail=None): self.controllers=controllers;self.fail=fail
    def call(self,mac,cmd,args,rid,timeout=12):
        if self.fail and self.fail(mac,cmd,args): raise TimeoutError()
        if cmd=='cached_find':
            row={k:args[k] for k in ('origin','origin_boot','seq','dst','payload_hex')}
            row.update(kind='destination_received',cursor=777)
            return dict(ok=True,cmd='cached_find',node_id=mac,observer=mac,boot_id=args['boot_id'],source='reader_cache',gap=True,age_ms=5,records=[row],match_count=1,matches_truncated=False)
        response=self.controllers[mac].handle({'request_id':rid,'expected_mac':mac,'cmd':cmd,'args':args})
        if not response['ok']: raise ValueError(response['error'])
        return response['reply']

class Tests(unittest.TestCase):
    def fixture(self,directory,fail=None):
        boards={m:Board(m) for m in macs}
        controllers={m:legacy.Controller(str(Path(directory)/(str(i)+'.sqlite')),boards[m].exchange) for i,m in enumerate(macs)}
        client=Client(controllers,fail)
        self.addCleanup(lambda:[controller.db.close() for controller in controllers.values()])
        return boards,controllers,client
    def test_two_phases_two_overlapping_flows_and_readback(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            boards,controllers,client=self.fixture(d); events=[]
            phase_demo.run(lambda:client,Path(d)/'demo.sqlite',body,emit=events.append)
            self.assertEqual([e['phase'] for e in events if e['kind']=='phase_applied'],[0,1])
            sends=[e for e in events if e['kind']=='source_accepted']
            self.assertEqual(len(sends),4)
            for phase in (0,1):
                group=[e for e in sends if e['phase']==phase]
                self.assertEqual({x['flow_id'] for x in group},{'flow_1','flow_2'})
                self.assertLess(max(x['started_ns'] for x in group),min(x['finished_ns'] for x in group))
            self.assertEqual(boards[macs[0]].edges[:2],[[macs[1]],[macs[2]]])
            self.assertTrue(all(not b.enabled for b in boards.values()))
            self.assertEqual((events[-1]['state'],events[-1]['restoration']),('completed','restored'))
            for controller in controllers.values(): self.assertIsNone(controller._lease())
            for controller in controllers.values(): controller.db.close()
            controllers.clear()
    def test_unknown_send_stops_phase_and_remains_unknown(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            boards,controllers,client=self.fixture(d,lambda mac,cmd,args:cmd=='send' and mac==macs[0]); events=[]
            phase_demo.run(lambda:client,Path(d)/'demo.sqlite',body,emit=events.append)
            self.assertEqual([e['phase'] for e in events if e['kind']=='phase_applied'],[0])
            self.assertEqual(len([e for e in events if e['kind']=='send_unknown']),1)
            self.assertEqual((events[-1]['state'],events[-1]['restoration']),('failed','unknown'))
            for controller in controllers.values(): controller.db.close()
            controllers.clear()
    def test_unknown_filter_never_advances_and_reports_unknown(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            boards,controllers,client=self.fixture(d,lambda mac,cmd,args:cmd=='link_filter' and mac==macs[0] and 'allow' in args);events=[]
            phase_demo.run(lambda:client,Path(d)/'demo.sqlite',body,emit=events.append)
            self.assertFalse(any(e['kind']=='phase_applied' for e in events))
            self.assertFalse(any(e['kind']=='source_accepted' for e in events))
            self.assertEqual(events[-1]['restoration'],'unknown')
            for controller in controllers.values(): controller.db.close()
            controllers.clear()
    def test_log_failure_cannot_skip_cleanup(self):
        for fail_kind in ('phase_applied','restoration_started','finished'):
            with self.subTest(fail_kind=fail_kind), tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
                boards,controllers,client=self.fixture(d); events=[]
                actual_connect=sqlite3.connect
                class FailJournal:
                    def __init__(self,conn): self.conn=conn;self.failed=False
                    def execute(self,sql,params=()):
                        if sql.startswith('INSERT INTO events') and params[0]==fail_kind: self.failed=True
                        if self.failed: raise sqlite3.OperationalError('simulated disk failure')
                        return self.conn.execute(sql,params)
                    def commit(self): return self.conn.commit()
                    def close(self): return self.conn.close()
                with patch.object(phase_demo.sqlite3,'connect',side_effect=lambda *a,**k:FailJournal(actual_connect(*a,**k))):
                    outcome=phase_demo.run(lambda:client,Path(d)/'demo.sqlite',body,emit=events.append)
                self.assertTrue(all(not b.enabled for b in boards.values()))
                self.assertEqual(outcome['restoration'],'unknown');self.assertTrue(outcome['journal_failed'])
                if fail_kind=='phase_applied': self.assertFalse(any(e['kind']=='source_accepted' for e in events))
                for controller in controllers.values(): controller.db.close()
                controllers.clear()
    def test_uncertain_run_keeps_busy_across_restart(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            boards,controllers,client=self.fixture(d,lambda mac,cmd,args:cmd=='send' and mac==macs[0])
            coordinator=demo_http.Coordinator(d,lambda:client)
            coordinator.start_phase(body);deadline=time.monotonic()+4
            while time.monotonic()<deadline and body['request_id'] in coordinator.phase_stops: time.sleep(.01)
            status=coordinator.phase_status(body['request_id'])
            self.assertEqual(status['restoration'],'unknown');self.assertTrue(status['recovery_required'])
            next_body={**body,'request_id':'another-demo-002'}
            with self.assertRaises(ValueError): coordinator.start_phase(next_body)
            with self.assertRaises(ValueError): demo_http.Coordinator(d,lambda:client).start_phase(next_body)
            dual={'request_id':'dual-next-002','flows':[{'src':macs[0],'dst':macs[1],'payload_hex':'61'},
                                                        {'src':macs[2],'dst':macs[3],'payload_hex':'61'}]}
            with self.assertRaisesRegex(ValueError,'busy_or_recovery_required'): coordinator.start(dual)
            self.assertTrue((Path(d)/'.demo-unresolved').exists())
            for controller in controllers.values(): controller.db.close()
            controllers.clear()
    def test_unknown_dual_send_also_blocks_phase(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            boards,controllers,client=self.fixture(d,lambda mac,cmd,args:cmd=='send_manual' and mac==macs[0])
            coordinator=demo_http.Coordinator(d,lambda:client,receipt_budget=.1,receipt_interval=.01)
            dual={'request_id':'dual-next-002','flows':[{'src':macs[0],'dst':macs[1],'payload_hex':'61'},
                                                        {'src':macs[2],'dst':macs[3],'payload_hex':'61'}]}
            coordinator.start(dual);deadline=time.monotonic()+3
            while time.monotonic()<deadline and coordinator.status(dual['request_id'])['state']=='running': time.sleep(.01)
            self.assertEqual(coordinator.status(dual['request_id'])['state'],'unknown')
            with self.assertRaisesRegex(ValueError,'busy_or_recovery_required'): coordinator.start_phase(body)
            self.assertTrue((Path(d)/'.demo-unresolved').exists())
            time.sleep(.15)
            for controller in controllers.values(): controller.db.close()
            controllers.clear()
    def test_latch_release_failure_keeps_recovery_required(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            boards,controllers,client=self.fixture(d)
            coordinator=demo_http.Coordinator(d,lambda:client)
            original=Path.unlink
            def reject_latch(path,*args,**kwargs):
                if path.name=='.demo-unresolved': raise OSError('simulated filesystem error')
                return original(path,*args,**kwargs)
            with patch.object(Path,'unlink',reject_latch):
                coordinator.start_phase(body);deadline=time.monotonic()+5
                while time.monotonic()<deadline and body['request_id'] in coordinator.phase_stops: time.sleep(.01)
            status=coordinator.phase_status(body['request_id'])
            self.assertTrue(status['recovery_required']);self.assertEqual(status['restoration'],'unknown')
            with self.assertRaises(ValueError): coordinator.start_phase({**body,'request_id':'new-phase-002'})
            for controller in controllers.values(): controller.db.close()
            controllers.clear()
    def test_http_coordinator_stop_and_persistent_id(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            boards,controllers,client=self.fixture(d)
            coordinator=demo_http.Coordinator(d,lambda:client)
            response=coordinator.start_phase(body);self.assertEqual(response['state'],'running')
            with self.assertRaises(ValueError): coordinator.start_phase(body)
            deadline=time.monotonic()+3
            while time.monotonic()<deadline and not any(e['kind']=='phase_applied' for e in coordinator.phase_status(body['request_id'])['events']): time.sleep(.01)
            self.assertEqual(coordinator.stop_phase(body['request_id'])['state'],'stopping')
            while time.monotonic()<deadline and coordinator.phase_status(body['request_id'])['state'] in ('running','stopping'): time.sleep(.01)
            status=coordinator.phase_status(body['request_id'])
            self.assertEqual(status['state'],'stopped');self.assertEqual(status['restoration'],'restored')
            recovered=demo_http.Coordinator(d,lambda:client).phase_status(body['request_id'])
            self.assertEqual(recovered['state'],'stopped');self.assertEqual(recovered['restoration'],'restored')
            self.assertTrue(recovered['current_service_idle'])
            for controller in controllers.values(): controller.db.close()
            controllers.clear()

    def test_historical_journal_recovers_without_sending(self):
        with tempfile.TemporaryDirectory() as d:
            rid="phase-historic-001"; path=Path(d)/(rid+".phase.sqlite"); db=sqlite3.connect(path)
            db.execute("CREATE TABLE events(seq INTEGER PRIMARY KEY,kind TEXT,value TEXT)")
            for n,event in enumerate([{"kind":"restoration_started"},{"kind":"finished","state":"completed","restoration":"restored","remote_phase_barrier":False}],1):
                db.execute("INSERT INTO events VALUES(?,?,?)",(n,event["kind"],json.dumps(event)))
            db.commit();db.close()
            c=demo_http.Coordinator(d,lambda:self.fail("must not contact device"))
            status=c.phase_status(rid)
            self.assertEqual((status["state"],status["restoration"]),("completed","restored"))
            self.assertEqual(status["status_source"],"historical_journal")
            self.assertTrue(status["current_service_idle"])

    def test_missing_old_id_is_not_fabricated_and_does_not_block_new_run(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            boards,controllers,client=self.fixture(d)
            c=demo_http.Coordinator(d,lambda:client)
            self.assertEqual(c.phase_status('phase-missing-001')['state'],'not_found')
            self.assertTrue(c.service_status()['current_service_idle'])
            self.assertEqual(c.start_phase(body)['state'],'running')
            deadline=time.monotonic()+6
            while time.monotonic()<deadline and body['request_id'] in c.phase_stops: time.sleep(.02)
            self.assertEqual(c.phase_status(body['request_id'])['restoration'],'restored')
            for controller in controllers.values(): controller.db.close()
            controllers.clear()

    def test_incomplete_or_latched_history_never_proves_restoration(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            rid='phase-history-001';db=sqlite3.connect(Path(d)/(rid+'.phase.sqlite'))
            db.execute('CREATE TABLE events (seq INTEGER PRIMARY KEY,kind TEXT,value TEXT)')
            event={'kind':'restoration_started'}
            db.execute('INSERT INTO events VALUES (1,?,?)',(event['kind'],json.dumps(event)));db.commit();db.close()
            c=demo_http.Coordinator(d,lambda:self.fail('must not contact device'))
            self.assertEqual(c.phase_status(rid)['state'],'unknown_after_restart')
            db=sqlite3.connect(Path(d)/(rid+'.phase.sqlite'))
            event={'kind':'finished','state':'completed','restoration':'restored','remote_phase_barrier':False}
            db.execute('INSERT INTO events VALUES (2,?,?)',(event['kind'],json.dumps(event)));db.commit();db.close()
            (Path(d)/'.demo-unresolved').write_text('{}',encoding='utf-8')
            c=demo_http.Coordinator(d,lambda:self.fail('must not contact device'))
            status=c.phase_status(rid)
            self.assertEqual(status['state'],'unknown_after_restart');self.assertTrue(status['recovery_required'])
            self.assertFalse(status['current_service_idle'])
            self.assertEqual(c.service_status()['state'],'recovery_required')
    def test_historical_no_write_preflight_failure_is_not_needed(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            rid='phase-empty-001';path=Path(d)/(rid+'.phase.sqlite');db=sqlite3.connect(path)
            db.execute('CREATE TABLE events (seq INTEGER PRIMARY KEY,kind TEXT,value TEXT)')
            for index,event in enumerate([{'kind':'preflight_started'},{'kind':'error','reason':'preflight_unavailable_or_busy'},
                    {'kind':'finished','state':'failed','restoration':'not_needed','remote_phase_barrier':False}],1):
                db.execute('INSERT INTO events VALUES (?,?,?)',(index,event['kind'],json.dumps(event)))
            db.commit();db.close()
            c=demo_http.Coordinator(d,lambda:self.fail('must not contact device'))
            status=c.phase_status(rid)
            self.assertEqual((status['state'],status['restoration']),('failed','not_needed'))
            self.assertTrue(status['current_service_idle'])
    def test_actual_loopback_http_contract(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            boards,controllers,client=self.fixture(d)
            coordinator=demo_http.Coordinator(d,lambda:client)
            server=ThreadingHTTPServer(('127.0.0.1',0),demo_http.make_handler(coordinator))
            thread=threading.Thread(target=server.serve_forever);thread.start()
            base='http://127.0.0.1:%d/api/v1/demo/multi-phase' % server.server_port
            try:
                with urllib.request.urlopen(base+'/service-status',timeout=5) as r:
                    self.assertEqual(json.load(r)['state'],'idle')
                req=urllib.request.Request(base,json.dumps(body).encode(),{'Content-Type':'application/json'},method='POST')
                with urllib.request.urlopen(req,timeout=5) as r: self.assertEqual(r.status,202)
                deadline=time.monotonic()+6
                while time.monotonic()<deadline:
                    with urllib.request.urlopen(base+'/'+body['request_id'],timeout=5) as r: status=json.load(r)
                    if status['state'] not in ('running','stopping'): break
                    time.sleep(.05)
                self.assertEqual(status['state'],'completed');self.assertEqual(status['restoration'],'restored')
                self.assertEqual(len([e for e in status['events'] if e['kind']=='source_accepted']),4)
                while time.monotonic()<deadline and status['receipt_collection']['state']!='complete':
                    time.sleep(.02)
                    with urllib.request.urlopen(base+'/'+body['request_id'],timeout=5) as r: status=json.load(r)
                observations=[e for e in status['events'] if e['kind']=='destination_received']
                self.assertEqual(len(observations),4)
                self.assertTrue(all(type(e.get('at_ms')) is int and type(e.get('observed_at_ms')) is int for e in observations))
                self.assertEqual({e['flow_id'] for e in observations},{'flow_1','flow_2'})
                self.assertEqual(len({e['request_id'] for e in observations}),4)
            finally:
                server.shutdown();server.server_close();thread.join()
                for controller in controllers.values(): controller.db.close()
                controllers.clear()

    def test_receipt_mismatch_one_flow_does_not_block_other(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            boards,controllers,client=self.fixture(d)
            original=client.call
            def call(mac,cmd,args,rid,timeout=12):
                reply=original(mac,cmd,args,rid,timeout=timeout)
                if cmd=='cached_find' and mac==macs[1]: reply['records'][0]['seq']+=1
                return reply
            client.call=call
            coordinator=demo_http.Coordinator(d,lambda:client,receipt_budget=.3,receipt_interval=.03)
            coordinator.start_phase(body);deadline=time.monotonic()+6
            while time.monotonic()<deadline:
                status=coordinator.phase_status(body['request_id'])
                if status['state']=='completed' and status['receipt_collection']['state']=='complete': break
                time.sleep(.02)
            received=[e for e in status['events'] if e['kind']=='destination_received']
            unknown=[e for e in status['events'] if e['kind']=='destination_unknown']
            self.assertEqual(len(received),2);self.assertTrue(all(e['flow_id']=='flow_2' for e in received))
            self.assertEqual(len(unknown),2);self.assertTrue(all(e['flow_id']=='flow_1' for e in unknown))
            self.assertEqual(status['restoration'],'restored')
            for controller in controllers.values(): controller.db.close()
            controllers.clear()
    def test_slow_cache_does_not_delay_filter_restoration(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            boards,controllers,client=self.fixture(d); original=client.call
            def call(mac,cmd,args,rid,timeout=12):
                if cmd=='cached_find' and mac==macs[1]: time.sleep(1.5)
                return original(mac,cmd,args,rid,timeout=timeout)
            client.call=call
            coordinator=demo_http.Coordinator(d,lambda:client,receipt_budget=5,receipt_interval=.01)
            coordinator.start_phase(body);deadline=time.monotonic()+8
            while time.monotonic()<deadline:
                status=coordinator.phase_status(body['request_id'])
                if status['state']=='completed': break
                time.sleep(.02)
            self.assertEqual(status['restoration'],'restored')
            self.assertGreater(status['receipt_collection']['pending'],0)
            self.assertTrue(all(not board.enabled for board in boards.values()))
            while time.monotonic()<deadline and coordinator.phase_status(body['request_id'])['receipt_collection']['state']!='complete': time.sleep(.05)
            self.assertEqual(coordinator.phase_status(body['request_id'])['receipt_collection']['state'],'complete')
            for controller in controllers.values(): controller.db.close()
            controllers.clear()

if __name__=='__main__': unittest.main()
