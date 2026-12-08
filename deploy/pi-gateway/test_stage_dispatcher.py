import json,sys,tempfile,time,unittest,sqlite3,threading
from pathlib import Path
from unittest.mock import patch
from stage_dispatcher import StageDispatcher
from stage_reserving_injector import StageReservingInjector
from one_owner import OneOwner
from one_owner import OwnedWorker
from unified_dispatcher import UnifiedDispatcher
from remote_worker import Worker
W=Path(__file__).resolve().parent/'local-workbench'
sys.path.insert(0,str(W));sys.path.insert(0,str(W/'tests'/'mid_baseline'))
from test_tailnet_mobility_e2050 import A,B,C,D,FakePi
from tools.mobile_gateway.inject import SerialInjector
from tools.mobile_gateway.mobility import MobilityRunner
from tools.mobile_gateway import mobility as mobility_module
from tools.mobile_gateway.packets import PacketStore

class Channel:
    def __init__(self):self.events=[];self.reserved=[];self.stop=False;self.drop_once=False
    def control(self,identity,plan,claim):
        state=self.events[-1][1]['outcome'] if self.events and self.events[-1][0]=='finished' else 'running'
        return {'run_id':plan['run_id'],'stop_requested':self.stop,'state':state}
    def reserve(self,identity,plan,claim,packet):
        self.reserved.append(packet)
        return {'run_id':plan['run_id'],'packet_id':packet,'reserved':True,'fresh':True}
    def event(self,identity,plan,claim,seq,kind,data):
        if seq<=len(self.events):
            assert self.events[seq-1]==(kind,data)
        else:
            assert seq==len(self.events)+1;self.events.append((kind,data))
        if self.drop_once:
            self.drop_once=False;raise OSError('synthetic lost event ack')
        return {'run_id':plan['run_id'],'cursor':seq,'accepted':True}
    def poll(self,identity):return None

class DispatcherTests(unittest.TestCase):
    def test_new_claim_resets_previous_receipt_wait_clock(self):
        class Runner:
            def __init__(self):self.stop_event=threading.Event()
            def event(self,*a,**k):pass
        class Owner:
            def __init__(self):self.runner=Runner()
            def start_stage(self,task):return {'run_id':'local_02','state':'running'}
        class Injector:
            def bind(self,*args,**kwargs):pass
        with tempfile.TemporaryDirectory() as tmp:
            ident={'site_id':'lab_01','gateway_id':'gateway_1'};d=StageDispatcher(Path(tmp)/'state.sqlite',ident,object(),Owner(),Injector())
            plan={**ident,'run_id':'stage_02','kind':'workbench_stage_v1','task':{'request_id':'stage_02','mode':'manual','path':[A,B],'payload_hex':'6869'}}
            try:
                d.finished_at=1.0;d.start({'plan':plan,'claim_id':'a'*64})
                self.assertIsNone(d.finished_at)
            finally:d.close()
    def test_cloud_unknown_after_final_ack_retains_guard_and_records_ack(self):
        class C:
            def event(self,*args):return {'accepted':True}
            def control(self,*args):return {'state':'unknown'}
        class I:
            def release_deferred(self,*args):raise AssertionError('must not release unknown')
        d=StageDispatcher.__new__(StageDispatcher);d.lock=threading.RLock();d.active='stage_01'
        d.plan={'run_id':'stage_01'};d.claim='a'*64;d.identity={};d.channel=C();d.injector=I()
        d.db=sqlite3.connect(':memory:',isolation_level=None)
        d.db.execute('CREATE TABLE stage(id TEXT,state TEXT)');d.db.execute("INSERT INTO stage VALUES('stage_01','finishing')")
        d.db.execute('CREATE TABLE stage_events(id TEXT,seq INTEGER,kind TEXT,data TEXT,ack INTEGER)')
        d.db.execute("INSERT INTO stage_events VALUES('stage_01',1,'finished','{\"outcome\":\"completed\"}',0)")
        try:
            with self.assertRaisesRegex(ValueError,'terminal state not confirmed'):d.send_one()
            self.assertEqual(d.db.execute('SELECT state FROM stage').fetchone()[0],'unknown')
            self.assertEqual(d.db.execute('SELECT ack FROM stage_events').fetchone()[0],1)
        finally:d.db.close()

    def test_skipped_phase_stops_and_marks_unknown_before_later_write(self):
        class Runner:
            def __init__(self):self.stop_event=threading.Event()
            def event(self,*args,**kwargs):pass
        class Owner:
            def __init__(self):self.runner=Runner()
        with tempfile.TemporaryDirectory() as tmp:
            owner=Owner();d=StageDispatcher(Path(tmp)/'state.sqlite',{},object(),owner,object())
            d.active='stage_01';d.plan={'task':{}}
            d.db.execute("INSERT INTO stage(id,plan,claim,state) VALUES('stage_01','{}','claim','running')")
            try:
                with self.assertRaisesRegex(ValueError,'phase skipped'):owner.runner.event('phase_skipped',phase=1)
                self.assertTrue(owner.runner.stop_event.is_set())
                self.assertEqual(d.db.execute('SELECT state FROM stage').fetchone()[0],'unknown')
            finally:d.close()

    def test_original_relay_handover_plan_runs_three_phases_with_fake_nodes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);pi=FakePi();pi.nodes[D]='host-d';pi.records[D]=[];pi.boots[D]=12
            cfg=root/'inject.json';cfg.write_text(json.dumps({'schema':'network.inject.v2','transport':'tailscale','max_payload_bytes':124}))
            store=PacketStore(root/'packets.sqlite');injector=StageReservingInjector(SerialInjector(cfg,tailnet_factory=lambda _:pi))
            runner=MobilityRunner(injector,store);owner=OneOwner(runner);channel=Channel()
            script={'name':'handover-test','tick_ms':1000,'nodes':[{'id':n,'mac':m} for n,m in zip('ABCD',(A,B,C,D))],
                    'timeline':[{'at_s':0,'links':[['A','C',True],['C','B',True],['A','D',False],['D','B',False]]},
                                {'at_s':1,'links':[['A','C',False],['C','B',False],['A','D',False],['D','B',False]]},
                                {'at_s':2,'links':[['A','C',False],['C','B',False],['A','D',True],['D','B',True]]}]}
            task={'mode':'script','scenario':'relay_handover','request_id':'handover_01','script':script,
                  'origin':A,'dst':B,'payload_hex':'6869','interval_ms':1000}
            identity={'site_id':'lab_01','gateway_id':'gateway_1'};plan={**identity,'run_id':task['request_id'],'kind':'workbench_stage_v1','task':task}
            dispatcher=StageDispatcher(root/'stage.sqlite',identity,channel,owner,injector)
            try:
                dispatcher.start({'plan':plan,'claim_id':'a'*64});deadline=time.monotonic()+10
                while time.monotonic()<deadline and dispatcher.active is not None:
                    dispatcher.step()
                    phases=[x[1]['phase_index'] for x in channel.events if x[0]=='phase_applied_expected']
                    if 2 in phases:channel.stop=True
                    time.sleep(.01)
                self.assertIn(2,phases);self.assertFalse(pi.active)
                self.assertEqual(len(channel.reserved),len(set(channel.reserved)))
            finally:runner.close();dispatcher.close();store.close()

    def test_restart_never_restarts_claimed_original_and_requires_audit(self):
        class R:
            def __init__(self):self.stop_event=threading.Event();self.injector=object()
            def event(self,*args,**kwargs):pass
        class O:
            def __init__(self):self.runner=R()
            def start_stage(self,*args):raise AssertionError('must not restart')
        class C:
            resolved=False
            def resolution(self,identity,plan,claim):
                return {'run_id':plan['run_id'],'resolved':self.resolved,'state':'resolved_unknown',
                        'evidence_ref':'audit-01','resolved_at_ms':123}
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'stage.sqlite';identity={'site_id':'lab_01','gateway_id':'gw_test'};owner=O();channel=C()
            d=StageDispatcher(path,identity,channel,owner,object())
            plan={**identity,'run_id':'stage_01','kind':'workbench_stage_v1','task':{'request_id':'stage_01'}}
            d.db.execute("INSERT INTO stage VALUES(?,?,?,?,'running')",('stage_01',json.dumps(plan),'a'*64,'local_01'))
            d.close();d=StageDispatcher(path,identity,channel,owner,object())
            try:
                self.assertTrue(d.blocked());self.assertFalse(d.reconcile_unknown())
                channel.resolved=True;self.assertTrue(d.reconcile_unknown());self.assertFalse(d.blocked())
                self.assertEqual(d.db.execute('SELECT state FROM stage').fetchone()[0],'resolved_unknown')
            finally:d.close()

    def test_restoration_started_blocks_new_reservation(self):
        d=StageDispatcher.__new__(StageDispatcher);d.lock=threading.RLock();d.active='stage_01'
        d.db=sqlite3.connect(':memory:',isolation_level=None)
        d.db.execute('CREATE TABLE stage(id TEXT,state TEXT)');d.db.execute("INSERT INTO stage VALUES('stage_01','running')")
        d.db.execute('CREATE TABLE stage_events(id TEXT,kind TEXT)')
        d.db.execute('CREATE TABLE stage_packets(id TEXT,packet TEXT,state TEXT)')
        d.db.execute("INSERT INTO stage_events VALUES('stage_01','restoration_started')")
        try:
            with self.assertRaisesRegex(ValueError,'not accepting'):d.reserve_packet('packet_01')
            self.assertEqual(d.db.execute('SELECT COUNT(*) FROM stage_packets').fetchone()[0],0)
        finally:d.db.close()

    def test_unacknowledged_phase_and_stop_blocks_reservation(self):
        d=StageDispatcher.__new__(StageDispatcher);d.lock=threading.RLock();d.active='stage_01'
        d.runner=type('Runner',(),{'stop_event':threading.Event()})();d.runner.stop_event.set()
        d.db=sqlite3.connect(':memory:',isolation_level=None)
        d.db.execute('CREATE TABLE stage(id TEXT,state TEXT)');d.db.execute("INSERT INTO stage VALUES('stage_01','running')")
        d.db.execute('CREATE TABLE stage_events(id TEXT,seq INTEGER,kind TEXT,data TEXT,ack INTEGER)')
        d.db.execute("INSERT INTO stage_events VALUES('stage_01',1,'phase_applied_expected','{}',0)")
        try:
            with self.assertRaisesRegex(ValueError,'acknowledgement unconfirmed'):d.reserve_packet('packet_01')
        finally:d.db.close()

    def test_unified_scheduler_runs_original_stage_before_cloud_poll(self):
        class Monitor:
            def current(self,modes):return []
        class Adapters:
            def available(self,modes):return modes
        class Cloud:
            def __init__(self):self.calls=[]
            def post(self,path,body,**kw):self.calls.append(path);return {'command':None}
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);pi=FakePi();cfg=root/'inject.json'
            cfg.write_text(json.dumps({'schema':'network.inject.v2','transport':'tailscale','max_payload_bytes':124}))
            store=PacketStore(root/'packets.sqlite');injector=StageReservingInjector(SerialInjector(cfg,tailnet_factory=lambda _:pi))
            runner=MobilityRunner(injector,store);owner=OneOwner(runner);channel=Channel();cloud=Cloud()
            identity={'site_id':'lab_01','gateway_id':'gateway_1'}
            task={'mode':'manual','path':[A,C,B],'payload_hex':'6869','request_id':'manual-test-003'}
            plan={**identity,'run_id':task['request_id'],'kind':'workbench_stage_v1','task':task}
            channel.offered=True
            def poll(_):
                if channel.offered:
                    channel.offered=False;return {'plan':plan,'claim_id':'a'*64}
            channel.poll=poll
            stage=StageDispatcher(root/'stage.sqlite',identity,channel,owner,injector)
            worker=Worker(root,identity,['tailscale'],cloud,Adapters(),Monitor())
            unified=UnifiedDispatcher(OwnedWorker(worker,owner),stage)
            try:
                with patch.object(mobility_module,'MANUAL_SETTLE_S',.05),patch.object(mobility_module,'MANUAL_HOLD_S',.5):
                    deadline=time.monotonic()+10
                    while time.monotonic()<deadline:
                        unified.step()
                        if channel.events and channel.events[-1][0]=='finished':break
                        self.assertEqual(cloud.calls,[])
                        time.sleep(.01)
                    self.assertEqual(channel.events[-1][0],'finished')
                    unified.step();self.assertTrue(cloud.calls)
                    self.assertEqual(len([c for c in pi.calls if c[1]=='send']),1)
            finally:runner.close();unified.close();store.close()

    def test_actual_workbench_runner_fake_nodes_durable_events(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);pi=FakePi();cfg=root/'inject.json';cfg.write_text(json.dumps({'schema':'network.inject.v2','transport':'tailscale','max_payload_bytes':124}))
            store=PacketStore(root/'packets.sqlite');injector=StageReservingInjector(SerialInjector(cfg,tailnet_factory=lambda _:pi))
            runner=MobilityRunner(injector,store);owner=OneOwner(runner);channel=Channel();channel.drop_once=True
            identity={'site_id':'lab_01','gateway_id':'gateway_1'}
            task={'mode':'manual','path':[A,C,B],'payload_hex':'6869','request_id':'manual-test-001'}
            plan={**identity,'run_id':task['request_id'],'kind':'workbench_stage_v1','task':task}
            dispatcher=StageDispatcher(root/'stage.sqlite',identity,channel,owner,injector)
            try:
                with patch.object(mobility_module,'MANUAL_SETTLE_S',.05),patch.object(mobility_module,'MANUAL_HOLD_S',.5):
                    dispatcher.start({'plan':plan,'claim_id':'a'*64});deadline=time.monotonic()+12
                    while time.monotonic()<deadline and dispatcher.active is not None:
                        try:dispatcher.step()
                        except OSError as exc:self.assertIn('synthetic lost',str(exc))
                        time.sleep(.01)
                    self.assertIsNone(dispatcher.active,runner.status())
                    kinds=[x[0] for x in channel.events]
                    self.assertIn('phase_transitioning',kinds);self.assertIn('phase_applied_expected',kinds)
                    self.assertIn('packet_submitted',kinds);self.assertIn('destination_received',kinds)
                    self.assertIn('restoration_restored',kinds);self.assertEqual(kinds[-1],'finished')
                    self.assertEqual(channel.reserved,[task['request_id']])
                    self.assertEqual(len([c for c in pi.calls if c[1]=='send']),1)
                    self.assertEqual(dispatcher.db.execute('SELECT state FROM stage').fetchone()[0],'completed')
            finally:runner.close();dispatcher.close();store.close()
