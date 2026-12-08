import threading, unittest, sys
from pathlib import Path
from local_workbench_bridge import LocalWorkbenchBridge

class Runner:
    def __init__(self):
        self.injector=object();self.lock=threading.RLock();self.data={'run_id':None,'restoration':'not_required'};self.calls=[]
    def start_request(self,body):
        self.calls.append(body);self.data={'run_id':'local-run','state':'running','restoration':'armed'};return dict(self.data)
    def status(self):return dict(self.data)
    def stop(self):self.data['state']='stopping';return dict(self.data)

class BridgeTests(unittest.TestCase):
    def test_manual_body_passes_actual_workbench_validation(self):
        workbench=Path(__file__).resolve().parent/'local-workbench'
        sys.path.insert(0,str(workbench))
        try:
            from tools.mobile_gateway.mobility import prepare_user_plan
            a,b,c=('02:00:00:00:00:01','02:00:00:00:00:02','02:00:00:00:00:03')
            body={'mode':'manual','request_id':'request_1','path':[a,b,c],'payload_hex':'6869'}
            plan,task=prepare_user_plan(body,{a,b,c},160)
            self.assertEqual(task['request_id'],body['request_id'])
            self.assertEqual(task['expected_path'],[a,b,c])
            self.assertEqual(plan['steps'][0]['allow'][b],[a,c])
        finally:sys.path.remove(str(workbench))
    def test_same_owner_and_stable_request_are_required(self):
        runner=Runner()
        with self.assertRaises(ValueError): LocalWorkbenchBridge(runner,shared_owner=object())
        bridge=LocalWorkbenchBridge(runner,shared_owner=runner.injector)
        with self.assertRaises(ValueError):bridge.start({'request_id':'short'})
        task={'mode':'manual','request_id':'request_1','path':['a','b'],'payload_hex':'6869'}
        result=bridge.start(task)
        self.assertEqual(result['run_id'],'local-run');self.assertEqual(runner.calls,[task])
    def test_stop_targets_only_same_run_and_does_not_claim_restored(self):
        runner=Runner();bridge=LocalWorkbenchBridge(runner,shared_owner=runner.injector)
        bridge.start({'request_id':'request_1'})
        with self.assertRaises(ValueError):bridge.stop('old-run')
        self.assertEqual(bridge.stop('local-run')['restoration'],'armed')
        self.assertEqual(bridge.status('local-run')['state'],'stopping')
