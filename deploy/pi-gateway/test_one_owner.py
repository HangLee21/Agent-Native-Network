import tempfile, threading, unittest, sys
from pathlib import Path
from one_owner import OneOwner, OwnedWorker
from stage_reserving_injector import StageReservingInjector
from remote_worker import Worker
from test_two_source_once import RUN, CLAIM, IDENTITY, Adapters, Monitor

WORKBENCH = Path(__file__).resolve().parent/'local-workbench'
sys.path.insert(0, str(WORKBENCH))
from tools.mobile_gateway.inject import SerialInjector

class FakeRunner:
    def __init__(self, injector):
        self.injector=injector; self.lock=threading.RLock(); self.data={'run_id':None}
    def start_request(self, task):
        with self.lock:
            self.injector.reserve_mobility('local-run')
            self.data={'run_id':'local-run','state':'running','restoration':'armed'}
            return dict(self.data)
    def status(self): return dict(self.data)
    def stop(self): self.data['state']='stopping'; return dict(self.data)
    def restored(self):
        self.injector.release_mobility('local-run')
        self.data.update(state='completed',restoration='restored')

class OwnerTests(unittest.TestCase):
    def test_audited_old_unknowns_block_poll_until_all_resolved(self):
        import json
        from test_two_source_once import FLOW1
        class Cloud:
            def __init__(self):self.resolved=False;self.polls=0
            def post(self,path,body,**kw):
                if path.endswith('/resolution'):
                    return {'request_id':body['command']['request_id'],'resolved':self.resolved,'state':'resolved_unknown','evidence_ref':'audit-1','resolved_at_ms':1}
                self.polls+=1;return {'command':None}
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp);cloud=Cloud();owner=OneOwner(FakeRunner(SerialInjector(config_path=base/'inject.json')))
            worker=Worker(base,IDENTITY,['tailscale'],cloud,Adapters(),Monitor())
            command={**IDENTITY,'transport':'tailscale',**{k:FLOW1[k] for k in ('request_id','src','dst','payload_hex')}}
            report=worker.report(CLAIM,'unknown','fixture')
            worker.db.execute('INSERT INTO work(request_id,claim_id,command,stage,report) VALUES(?,?,?,?,?)',
                              (command['request_id'],CLAIM,json.dumps(command),'done',json.dumps(report)))
            owned=OwnedWorker(worker,owner,cloud)
            try:
                owned.step();self.assertTrue(owned.held);self.assertEqual(cloud.polls,0)
                cloud.resolved=True;owned.next_resolution_attempt=0;owned.step()
                self.assertFalse(owned.held);self.assertEqual(cloud.polls,1)
                self.assertEqual(json.loads(worker.db.execute('SELECT report FROM work').fetchone()[0])['state'],'unknown')
            finally:owned.close()
    def test_restored_stage_retains_guard_until_cloud_terminal_confirmation(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw=SerialInjector(config_path=Path(tmp)/'inject.json');wrapped=StageReservingInjector(raw)
            wrapped.bind('stage_01',lambda _:None,allowed={('a','b','6869')})
            raw.reserve_mobility('local_01')
            wrapped.release_mobility('local_01')
            self.assertTrue((Path(tmp)/'control-guard.pending').exists())
            with self.assertRaises(ValueError):wrapped.unbind('stage_01',restoration_confirmed=True)
            with self.assertRaises(Exception):raw.reserve_mobility('other_01')
            wrapped.release_deferred('stage_01');wrapped.unbind('stage_01',restoration_confirmed=True)
            self.assertFalse((Path(tmp)/'control-guard.pending').exists())
    def test_owned_worker_holds_guard_on_single_unknown(self):
        from test_two_source_once import FLOW1
        command={**IDENTITY,'transport':'tailscale',**{k:FLOW1[k] for k in ('request_id','src','dst','payload_hex')},'claim_id':CLAIM}
        class Cloud:
            def post(self,path,body,**kw):
                if '/poll' in path:return {'command':command}
                return {'request_id':FLOW1['request_id'],'state':body['state']}
        class Adapter:
            def available(self,modes):return modes
            def execute(self,cmd,pre_dispatch=None):return {'status':'unknown','reason':'fixture'}
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp);runner=FakeRunner(SerialInjector(config_path=base/'inject.json'));owner=OneOwner(runner)
            worker=Worker(base,IDENTITY,['tailscale'],Cloud(),Adapter(),Monitor())
            owned=OwnedWorker(worker,owner)
            try:
                owned.step();owned.step();owned.step()
                self.assertTrue(owned.held)
                with self.assertRaises(ValueError):owner.start_stage({'request_id':'request_1'})
                self.assertTrue((base/'control-guard.pending').exists())
            finally:owned.close()

    def test_dual_worker_and_workbench_share_persistent_guard(self):
        class Channel:
            offered=True
            def poll(self,*_):
                if self.offered:
                    self.offered=False
                    return {'run':RUN,'claim_id':CLAIM}
            def event(self,*_):return True
            def resolution(self,*_):raise AssertionError('unexpected resolution')
        class Cloud:
            def post(self,*a,**kw):return {'command':None}
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)
            injector=SerialInjector(config_path=base/'inject.json')
            runner=FakeRunner(injector); owner=OneOwner(runner); adapters=Adapters()
            worker=Worker(base,IDENTITY,['tailscale'],Cloud(),adapters,Monitor(),run_channel=Channel())
            owned=OwnedWorker(worker,owner)
            try:
                owned.step()
                self.assertEqual(worker.db.execute('SELECT count(*) FROM pending_dual_claim').fetchone()[0], 1)
                self.assertEqual(len(adapters.sent), 0)
                # A cloud claim alone does not execute; local work can finish first.
                owner.start_stage({'request_id':'local_before_dual'})
                runner.restored()
                owned.step()
                with self.assertRaises(ValueError): owner.start_stage({'request_id':'request_1'})
                while worker.scenarios.next_delivery(): owned.step()
                self.assertEqual(worker.scenarios.snapshot(RUN['run_id'])['state'],'completed')
                self.assertEqual(len(adapters.sent),2)
                self.assertFalse(owned.held)
                self.assertEqual(owner.start_stage({'request_id':'request_1'})['state'],'running')
                runner.restored()
            finally:owned.close()

    def test_cloud_and_original_guard_exclude_each_other_and_unknown_persists(self):
        with tempfile.TemporaryDirectory() as tmp:
            injector=SerialInjector(config_path=Path(tmp)/'inject.json'); runner=FakeRunner(injector); owner=OneOwner(runner)
            task={'mode':'manual','request_id':'request_1','path':['a','b'],'payload_hex':'6869'}
            owner.begin_cloud('run_0001')
            self.assertTrue((Path(tmp)/'control-guard.pending').exists())
            with self.assertRaises(ValueError): owner.start_stage(task)
            self.assertFalse(owner.finish_cloud('run_0001',outcome='unknown',evidence_complete=False))
            with self.assertRaises(ValueError): owner.begin_cloud('run_0002')
            restarted=OneOwner(FakeRunner(SerialInjector(config_path=Path(tmp)/'inject.json')))
            with self.assertRaises(Exception): restarted.begin_cloud('run_0003')
            self.assertTrue(owner.finish_cloud('run_0001',outcome='completed',evidence_complete=True))
            self.assertEqual(owner.start_stage(task)['state'],'running')
            with self.assertRaises(Exception): owner.begin_cloud('run_0002')
            self.assertEqual(owner.stop_stage('local-run')['restoration'],'armed')
            runner.restored(); owner.begin_cloud('run_0002')
            self.assertTrue(owner.finish_cloud('run_0002',outcome='failed_safe',evidence_complete=True))
