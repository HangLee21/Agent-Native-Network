import json,sys,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
from stage_reserving_injector import StageReservingInjector
W=Path(__file__).resolve().parent/'local-workbench'
sys.path.insert(0,str(W));sys.path.insert(0,str(W/'tests'/'mid_baseline'))
from test_tailnet_mobility_e2050 import A,B,C,FakePi
from tools.mobile_gateway.inject import SerialInjector
from tools.mobile_gateway.mobility import MobilityRunner
from tools.mobile_gateway import mobility as mobility_module
from tools.mobile_gateway.packets import PacketStore

class RealRunnerFixture(unittest.TestCase):
    def test_lost_reservation_never_sends_and_restores_filters(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); pi=FakePi(); cfg=root/'inject.json'
            cfg.write_text(json.dumps({'schema':'network.inject.v2','transport':'tailscale','max_payload_bytes':124}))
            store=PacketStore(root/'packets.sqlite')
            injector=StageReservingInjector(SerialInjector(cfg,tailnet_factory=lambda _:pi))
            runner=MobilityRunner(injector,store)
            def lost(_):raise TimeoutError('synthetic lost reservation reply')
            injector.bind('stage_01',lost,allowed={(A,B,'6869')})
            task={'mode':'manual','path':[A,C,B],'payload_hex':'6869','request_id':'manual-test-002'}
            try:
                with patch.object(mobility_module,'MANUAL_SETTLE_S',.05):
                    runner.start_request(task); deadline=time.monotonic()+8
                    while time.monotonic()<deadline and runner.status()['state'] not in ('completed','failed'):time.sleep(.02)
                    state=runner.status();self.assertEqual(state['state'],'failed',state)
                    self.assertEqual(state['restoration'],'restored');self.assertFalse(pi.active)
                    self.assertFalse(any(x[1]=='send' for x in pi.calls))
                    injector.release_deferred('stage_01');injector.unbind('stage_01',restoration_confirmed=True)
            finally:runner.close();store.close()

    def test_manual_reservation_before_actual_runner_send_and_restore(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);pi=FakePi();cfg=root/'inject.json'
            cfg.write_text(json.dumps({'schema':'network.inject.v2','transport':'tailscale','max_payload_bytes':124}))
            store=PacketStore(root/'packets.sqlite')
            injector=StageReservingInjector(SerialInjector(cfg,tailnet_factory=lambda _:pi))
            runner=MobilityRunner(injector,store);reserved=[]
            def reserve(packet):
                self.assertFalse(any(c[1]=='send' for c in pi.calls))
                reserved.append(packet);return {'run_id':'stage_01','packet_id':packet,'reserved':True,'fresh':True}
            injector.bind('stage_01',reserve,allowed={(A,B,'6869')})
            task={'mode':'manual','path':[A,C,B],'payload_hex':'6869','request_id':'manual-test-001'}
            try:
                with patch.object(mobility_module,'MANUAL_SETTLE_S',.05),patch.object(mobility_module,'MANUAL_HOLD_S',.2):
                    runner.start_request(task);deadline=time.monotonic()+8
                    while time.monotonic()<deadline and runner.status()['state'] not in ('completed','failed'):time.sleep(.02)
                    state=runner.status();self.assertEqual(state['state'],'completed',state)
                    self.assertEqual(state['restoration'],'restored');self.assertFalse(pi.active)
                    self.assertEqual(reserved,['manual-test-001'])
                    self.assertEqual(len([x for x in pi.calls if x[1]=='send']),1)
                    injector.release_deferred('stage_01');injector.unbind('stage_01',restoration_confirmed=True)
            finally:runner.close();store.close()
