import sys,tempfile,threading,unittest
from pathlib import Path
from phase_reserving_client import PhaseReservingClient
W=Path(__file__).resolve().parent/'local-workbench'
sys.path.insert(0,str(W));sys.path.insert(0,str(W/'tests'/'mid_baseline'))
import test_phase_integration_m077 as fixture_module
from tools.mobile_gateway import phase_demo

class ActualPhaseTests(unittest.TestCase):
    def test_original_four_node_two_flow_reserves_before_sends(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            fixture=fixture_module.Tests();boards,controllers,client=fixture.fixture(tmp);reserved=[];lock=threading.Lock();events=[];stop=threading.Event()
            def reserve(src,dst,payload,rid):
                with lock:
                    if rid in reserved:raise AssertionError('duplicate request')
                    reserved.append(rid)
                return {'run_id':'phase_001','packet_id':rid,'reserved':True,'fresh':True}
            try:
                b=fixture_module.body; n=b['bindings']; allowed={(n['A'],n['B'],b['payload_hex']),(n['C'],n['D'],b['payload_hex'])}
                result=phase_demo.run(lambda:PhaseReservingClient(client,'phase_001',reserve,stop,allowed),Path(tmp)/'test.phase.sqlite',b,stop=stop,emit=events.append)
                accepted=[e for e in events if e['kind']=='source_accepted']
                self.assertEqual(result['restoration'],'restored');self.assertEqual(len(accepted),4)
                self.assertEqual(set(reserved),{e['request_id'] for e in accepted})
                self.assertEqual([e['phase'] for e in events if e['kind']=='phase_applied'],[0,1])
                self.assertTrue(all(not board.enabled for board in boards.values()))
            finally:fixture.doCleanups()
