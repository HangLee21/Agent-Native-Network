"""E2-050 user content / expected path tests: local mock only, never hardware."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from http.client import HTTPConnection
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from test_tailnet_mobility_e2050 import A,B,C,D,FakePi,script
from tools.mobile_gateway.inject import SerialInjector
from tools.mobile_gateway.mobility import MobilityRunner, prepare_user_plan
from tools.mobile_gateway import mobility as mobility_module
from tools.mobile_gateway.packets import PacketStore
from tools.mobile_gateway.server import Gateway
from tools.mobile_gateway.studio import Studio, StudioHandler

class UserTasks(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='E2050-user-'); self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name); self.pi=FakePi()
        self.config=self.root/'inject.json'; self.config.write_text(json.dumps({'schema':'network.inject.v2','transport':'tailscale','max_payload_bytes':124}))
        self.store=PacketStore(self.root/'packets.sqlite'); self.injector=SerialInjector(self.config,tailnet_factory=lambda _:self.pi)
        self.runner=MobilityRunner(self.injector,self.store)
        self.body={'mode':'manual','path':[A,C,B],'payload_hex':'48656c6c6f20e4bda0e5a5bd','request_id':'manual-test-001'}
    def tearDown(self): self.runner.close(); self.store.close()
    def wait(self,pred,seconds=8):
        deadline=time.monotonic()+seconds
        while time.monotonic()<deadline:
            if pred(): return
            time.sleep(.02)
        self.fail('condition timed out: '+str(self.runner.status()))
    def test_manual_path_user_payload_one_send_persistent_dedup(self):
        started=self.runner.start_request(self.body); run=started['run_id']
        self.assertEqual(started['expected_path'],[A,C,B]); self.assertEqual(started['path_semantics'],'allowed_adjacent_pairs_not_forced')
        self.assertEqual(started['send_policy'],'once'); self.assertTrue(self.runner.start_request(self.body)['replayed'])
        self.wait(lambda:any(e['kind']=='destination_received' for e in self.runner.status()['events']))
        self.assertTrue(any(e['kind']=='relay_received' and e['observer']==C for e in self.runner.status()['events']))
        sends=[c for c in self.pi.calls if c[1]=='send']
        self.assertEqual(len(sends),1); self.assertEqual((sends[0][0],sends[0][2]['dst'],sends[0][2]['payload_hex'],sends[0][3]),(A,B,self.body['payload_hex'],self.body['request_id']))
        allowed={mac:args['allow'] for mac,cmd,args,_ in self.pi.calls if cmd=='link_filter' and 'allow' in args}
        self.assertEqual(allowed,{A:[C],C:sorted([A,B]),B:[C]})
        self.runner.stop(); self.wait(lambda:self.runner.status()['state']=='completed')
        self.assertEqual(self.runner.status()['restoration'],'restored'); self.assertFalse(self.pi.active)
        self.assertEqual(self.runner.evidence_history(run)['packets'][0]['request_id'],self.body['request_id'])
        count=len(self.pi.calls); again=self.runner.start_request(self.body)
        self.assertTrue(again['replayed']); self.assertEqual(again['run_id'],run); self.assertEqual(len(self.pi.calls),count)
        with self.assertRaisesRegex(ValueError,'another task'): self.runner.start_request(dict(self.body,payload_hex='ff'))
        self.runner.close(); self.store.close()
        self.store=PacketStore(self.root/'packets.sqlite'); self.runner=MobilityRunner(self.injector,self.store)
        replay=self.runner.start_request(self.body); self.assertTrue(replay['replayed']); self.assertEqual(replay['run_id'],run); self.assertEqual(len(self.pi.calls),count)
    def test_script_overrides_flow_and_sends_exact_content_periodically(self):
        body={'mode':'script','script':script(),'origin':A,'dst':B,'payload_hex':'0001027f','request_id':'script-test-001','interval_ms':1000}
        self.runner.start_request(body)
        self.wait(lambda:any(e['kind']=='packet_submitted' for e in self.runner.status()['events']))
        time.sleep(2.2)
        sends=[c for c in self.pi.calls if c[1]=='send']
        self.assertGreaterEqual(len(sends),2); self.assertTrue(all((x[0],x[2]['dst'],x[2]['payload_hex'])==(A,B,'0001027f') for x in sends))
        self.assertEqual(len({x[3] for x in sends}),len(sends)); self.assertEqual(self.runner.status()['send_policy'],'periodic')
        self.assertEqual(self.runner.status()['path_semantics'],'script_defined_allowed_links_not_forced')
        self.runner.stop(); self.wait(lambda:self.runner.status()['state']=='completed'); self.assertFalse(self.pi.active)
    def test_invalid_tasks_fail_before_device_calls(self):
        for body in (dict(self.body,path=[A,A,B]),dict(self.body,path=[A,D,B]),dict(self.body,payload_hex='f'),
                     dict(self.body,payload_hex='aa'*125),dict(self.body,extra='unexpected')):
            with self.subTest(body=body), self.assertRaises(ValueError): self.runner.start_request(body)
        self.assertEqual(self.pi.calls,[]); self.assertFalse(self.injector.status()['busy'])
    def test_legacy_script_still_uses_original_generated_payload(self):
        self.runner.start(script()); self.wait(lambda:any(c[1]=='send' for c in self.pi.calls))
        send=next(c for c in self.pi.calls if c[1]=='send')
        self.assertEqual(bytes.fromhex(send[2]['payload_hex']),('M072-'+send[3]).encode())
        self.runner.stop(); self.wait(lambda:self.runner.status()['state']=='completed'); self.assertFalse(self.pi.active)

    def test_manual_one_shot_naturally_restores_after_hold(self):
        with patch.object(mobility_module,'MANUAL_SETTLE_S',.05), patch.object(mobility_module,'MANUAL_HOLD_S',.2):
            self.runner.start_request(self.body); self.wait(lambda:self.runner.status()['state']=='completed',4)
            self.assertEqual(self.runner.status()['completion_reason'],'finished'); self.assertEqual(self.runner.status()['restoration'],'restored')
            self.assertFalse(self.pi.active); self.assertEqual(sum(c[1]=='send' for c in self.pi.calls),1)
            self.assertTrue(self.runner.start_request(self.body)['replayed'])

    def test_manual_deadline_elapsed_during_settling_never_sends(self):
        with patch.object(mobility_module,'MANUAL_SETTLE_S',.15), patch.object(mobility_module,'MANUAL_LIMIT_S',.05):
            self.runner.start_request(self.body); self.wait(lambda:self.runner.status()['state']=='failed',4)
            self.assertEqual(self.runner.status()['error'],'task expired before send')
            self.assertEqual(self.runner.status()['restoration'],'restored')
            self.assertFalse(any(c[1]=='send' for c in self.pi.calls)); self.assertFalse(self.pi.active)

    def test_manual_hold_does_not_repeat_board_preflight(self):
        original=self.pi.call
        def without_destination(mac,cmd,args,rid,*,timeout=None):
            result=original(mac,cmd,args,rid,timeout=timeout)
            if mac==B and cmd=='cached_find': result.update(records=[],match_count=0,matches_truncated=False)
            return result
        self.pi.call=without_destination
        with patch.object(mobility_module,'MANUAL_SETTLE_S',.05), patch.object(mobility_module,'MANUAL_HOLD_S',2):
            self.runner.start_request(self.body)
            self.wait(lambda:any(e['kind']=='packet_submitted' for e in self.runner.status()['events']))
            count=sum(c[1]=='info' for c in self.pi.calls); time.sleep(1.2)
            self.assertEqual(sum(c[1]=='info' for c in self.pi.calls),count)
            self.runner.stop(); self.wait(lambda:self.runner.status()['state']=='completed')
            self.assertFalse(self.pi.active)

    def test_new_request_cannot_bypass_active_run(self):
        self.runner.start_request(self.body)
        with self.assertRaisesRegex(ValueError,'already running'): self.runner.start_request(dict(self.body,request_id='manual-other-001'))
        self.runner.stop(); self.wait(lambda:self.runner.status()['state']=='completed')
        self.assertFalse(self.pi.active)

    def test_failed_restoration_keeps_devices_reserved(self):
        self.pi.fail_release=C; self.runner.start_request(self.body)
        self.wait(lambda:any(e['kind']=='settling' for e in self.runner.status()['events']))
        self.runner.stop(); self.wait(lambda:self.runner.status()['state']=='failed')
        self.assertEqual(self.runner.status()['restoration'],'failed'); self.assertTrue(self.injector.status()['busy'])
        with self.assertRaisesRegex(Exception,'busy'): self.runner.start_request(dict(self.body,request_id='manual-other-002'))

    def test_replayed_reserved_task_after_restart_stays_unknown(self):
        plan,task=prepare_user_plan(self.body,self.pi.nodes,124)
        claim,_=self.store.claim_injection(task['request_id'],task['origin'],task['dst'],task['payload_sha256'],len(bytes.fromhex(task['payload_hex'])))
        self.assertEqual(claim,'claimed')
        with self.store.lock:
            self.store.db.execute('INSERT INTO mobility_user_requests VALUES(?,?,?,?,?,?)',(task['request_id'],task['fingerprint'],'a'*32,'reserved',None,'not_required'))
            self.store.db.commit()
        value=self.runner.start_request(self.body)
        self.assertTrue(value['replayed']); self.assertEqual(value['state'],'unknown')
        self.assertEqual(value['path_semantics'],'allowed_adjacent_pairs_not_forced')
        self.assertEqual(self.pi.calls,[]); self.assertFalse(self.injector.status()['busy'])

    def test_stop_during_settling_restores_without_send(self):
        self.runner.start_request(self.body)
        self.wait(lambda:any(e['kind']=='settling' for e in self.runner.status()['events']))
        self.runner.stop(); self.wait(lambda:self.runner.status()['state']=='completed')
        self.assertEqual(self.runner.status()['completion_reason'],'stopped'); self.assertFalse(self.pi.active)
        self.assertFalse(any(c[1]=='send' for c in self.pi.calls))
        self.assertTrue(self.runner.start_request(self.body)['replayed']); self.assertFalse(any(c[1]=='send' for c in self.pi.calls))
    def test_stop_during_source_preflight_never_starts_send(self):
        entered=threading.Event(); release=threading.Event(); original=self.pi.call
        def call(mac,cmd,args,rid,*,timeout=None):
            if mac==A and cmd=='info' and self.injector.lock.locked():
                entered.set(); release.wait(4)
            return original(mac,cmd,args,rid,timeout=timeout)
        self.pi.call=call
        try:
            self.runner.start_request(self.body); self.assertTrue(entered.wait(7))
            self.runner.stop(); release.set(); self.wait(lambda:self.runner.status()['state']=='completed')
            self.assertEqual(self.runner.status()['completion_reason'],'stopped'); self.assertFalse(self.pi.active)
            self.assertFalse(any(c[1]=='send' for c in self.pi.calls))
            self.assertTrue(self.runner.start_request(self.body)['replayed'])
        finally: release.set()

    def test_storage_failure_before_send_never_skips_filter_restore(self):
        with patch.object(self.store,'finish_injection',side_effect=OSError('simulated disk error')):
            self.runner.start_request(self.body)
            self.wait(lambda:any(e['kind']=='settling' for e in self.runner.status()['events']))
            self.runner.stop(); self.wait(lambda:self.runner.status()['state']=='failed')
            self.assertEqual(self.runner.status()['restoration'],'restored'); self.assertFalse(self.pi.active)
            self.assertEqual(self.runner.status()['error'],'injection bookkeeping failed before send')
            self.assertFalse(any(c[1]=='send' for c in self.pi.calls))
            self.assertTrue(self.runner.start_request(self.body)['replayed'])

    def test_lost_send_response_and_partial_filter_failure_do_not_retry(self):
        self.pi.fail_apply=C; body=dict(self.body,request_id='manual-fail-001')
        self.runner.start_request(body); self.wait(lambda:self.runner.status()['state']=='failed')
        self.assertFalse(self.pi.active); self.assertEqual(self.runner.status()['restoration'],'failed')
        self.assertTrue(self.injector.status()['busy']); self.assertFalse(any(c[1]=='send' for c in self.pi.calls))
        self.assertTrue(self.runner.start_request(body)['replayed'])
        with self.assertRaisesRegex(Exception,'busy'): self.runner.start_request(dict(self.body,request_id='manual-other-003'))
    def test_lost_send_response_alone_is_not_retried(self):
        self.pi.fail_send=True; body=dict(self.body,request_id='manual-unknown-01')
        self.runner.start_request(body); self.wait(lambda:self.runner.status()['state']=='failed')
        self.assertFalse(self.pi.active); count=sum(c[1]=='send' for c in self.pi.calls); self.assertEqual(count,1)
        self.assertTrue(self.runner.start_request(body)['replayed']); self.assertEqual(sum(c[1]=='send' for c in self.pi.calls),count)
    def test_manual_contract_with_actual_e1_lease_controller(self):
        from tools.mid_baseline.gateway_probe.tailnet_control_core import Controller
        from tools.mobile_gateway.tailnet import TailnetClient
        mapping=self.root/'mapping.json'; mapping.write_text(json.dumps({'schema':'network.tailnet.v1','nodes':{A:'host-a',B:'host-b',C:'host-c'}}))
        flags={node:False for node in (A,B,C)}; board_sends=[]; boards={}
        def exchange_for(mac):
            def exchange(command):
                cmd=command['cmd']
                if cmd=='link_filter': flags[mac]=not command.get('clear',False)
                reply=dict(cmd=cmd,node_id=mac,ok=True,boot_id=12,link_filter_enabled=flags[mac],
                           mode='active',radio=True,stopping=False,locked_until_reset=False,link_mode_active='espnow')
                if cmd=='field_status': reply.update(latest_cursor=0)
                if cmd=='field_records': reply.update(records=[],after=command.get('after',0),truncated=False)
                if cmd=='send':
                    board_sends.append((mac,dict(command))); reply.update(origin=mac,dst=command['dst'],origin_boot=12,packet_seq=43)
                return reply
            return exchange
        for mac in (A,B,C): boards[mac]=Controller(str(self.root/('e1-'+mac[-2:]+'.sqlite')),exchange_for(mac))
        def wire(argv,**kwargs):
            request=json.loads(kwargs['input']); result=boards[request['expected_mac']].handle(request)
            return SimpleNamespace(returncode=0,stdout=json.dumps(result).encode())
        client=TailnetClient(mapping,runner=wire); self.injector.tailnet_factory=lambda _:client
        try:
            self.runner.start_request(self.body); self.wait(lambda:len(board_sends)==1)
            self.assertEqual(board_sends[0][0],A); self.assertEqual(board_sends[0][1]['payload_hex'],self.body['payload_hex'])
            self.runner.stop(); self.wait(lambda:self.runner.status()['state']=='completed')
            self.assertFalse(any(flags.values())); self.assertTrue(all(board._lease() is None for board in boards.values()))
        finally:
            self.runner.close()
            for board in boards.values(): board.db.close()

    def test_http_start_uses_same_existing_status_and_stop(self):
        run=self.root/'http-run'; run.mkdir()
        injector=SerialInjector(self.config,tailnet_factory=lambda _:self.pi)
        state=Studio(run,8791,packets_db=self.root/'http.sqlite',injector=injector)
        server=Gateway(('127.0.0.1',0),state,run); server.RequestHandlerClass=StudioHandler
        thread=threading.Thread(target=server.serve_forever,daemon=True); thread.start()
        def req(method,path,body=None):
            conn=HTTPConnection('127.0.0.1',server.server_port,timeout=5); headers={}; raw=None
            if body is not None: raw=json.dumps(body).encode(); headers={'Origin':'http://127.0.0.1:%d'%server.server_port,'Content-Type':'application/json'}
            try: conn.request(method,path,body=raw,headers=headers); r=conn.getresponse(); return r.status,json.loads(r.read())
            finally: conn.close()
        try:
            code,result=req('POST','/api/v1/mobility/start',self.body); self.assertEqual(code,200)
            self.assertEqual((result['mode'],result['expected_path']),('manual',[A,C,B]))
            self.assertTrue(req('POST','/api/v1/mobility/start',self.body)[1]['replayed'])
            self.assertEqual(req('POST','/api/v1/mobility/stop',{})[0],200)
            deadline=time.monotonic()+4
            while time.monotonic()<deadline and state.mobility.status()['state'] not in ('completed','failed'): time.sleep(.02)
            self.assertFalse(any(c[1]=='send' for c in self.pi.calls)); self.assertFalse(self.pi.active)
        finally: server.shutdown(); server.server_close(); thread.join(3); state.close()

if __name__=='__main__': unittest.main()
