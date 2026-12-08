import sys,tempfile,time,unittest
from pathlib import Path
from stage_reserving_injector import StageReservingInjector
from stage_dispatcher import StageDispatcher
from multiplex_runner import MultiplexRunner
from four_flow_runner import FourFlowRunner
from one_owner import OneOwner
W=Path(__file__).resolve().parent/'local-workbench'
sys.path.insert(0,str(W));sys.path.insert(0,str(W/'tests'/'mid_baseline'))
import test_phase_integration_m077 as fixture_module
from tools.mobile_gateway.inject import SerialInjector
from tools.mobile_gateway.mobility import MobilityRunner
from tools.mobile_gateway.packets import PacketStore

class Channel:
    def __init__(self):self.events=[];self.reserved=[]
    def control(self,ident,plan,claim):
        state=self.events[-1][1]['outcome'] if self.events and self.events[-1][0]=='finished' else 'running'
        return {'run_id':plan['run_id'],'stop_requested':False,'state':state}
    def reserve(self,ident,plan,claim,packet,flow):
        self.reserved.append((packet,flow));return {'run_id':plan['run_id'],'packet_id':packet,'reserved':True,'fresh':True}
    def event(self,ident,plan,claim,seq,kind,data):
        assert seq==len(self.events)+1;self.events.append((kind,data));return {'run_id':plan['run_id'],'cursor':seq,'accepted':True}
    def poll(self,ident):return None
    def resolution(self,*a):return {'resolved':False}

class FourFlowTests(unittest.TestCase):
    def test_one_uncertain_flow_stops_and_never_retries(self):
        class Refusing(Channel):
            def reserve(self,ident,plan,claim,packet,flow):
                self.reserved.append((packet,flow))
                return {'run_id':plan['run_id'],'packet_id':packet,'reserved':True,'fresh':flow!='flow_2'}
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root=Path(tmp);fixture=fixture_module.Tests();boards,controllers,client=fixture.fixture(tmp)
            injector=StageReservingInjector(SerialInjector(root/'inject.json',tailnet_factory=lambda _:client))
            store=PacketStore(root/'packets.sqlite');mobility=MobilityRunner(injector,store)
            four=FourFlowRunner(injector,lambda:client,root/'four');runner=MultiplexRunner(mobility,four);owner=OneOwner(runner);channel=Refusing()
            identity={'site_id':'lab_01','gateway_id':'gateway_1'};task={'mode':'four_flow_v1',**fixture_module.body}
            plan={**identity,'run_id':task['request_id'],'kind':'workbench_stage_v1','task':task}
            stage=StageDispatcher(root/'stage.sqlite',identity,channel,owner,injector)
            try:
                stage.start({'plan':plan,'claim_id':'a'*64});deadline=time.monotonic()+10
                while time.monotonic()<deadline and runner.status()['state'] not in ('completed','failed'):
                    stage.step();time.sleep(.01)
                self.assertEqual(runner.status()['state'],'failed')
                self.assertEqual(runner.status()['restoration'],'failed')
                ids=[p for p,_ in channel.reserved]
                self.assertEqual(len(ids),len(set(ids)))
                self.assertEqual(sum(1 for _,flow in channel.reserved if flow=='flow_2'),1)
            finally:four.close();mobility.close();stage.close();store.close();fixture.doCleanups()

    def test_original_phase_engine_cloud_reservations_and_receipts(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root=Path(tmp);fixture=fixture_module.Tests();boards,controllers,client=fixture.fixture(tmp)
            injector=StageReservingInjector(SerialInjector(root/'inject.json',tailnet_factory=lambda _:client))
            store=PacketStore(root/'packets.sqlite');mobility=MobilityRunner(injector,store)
            four=FourFlowRunner(injector,lambda:client,root/'four');runner=MultiplexRunner(mobility,four);owner=OneOwner(runner);channel=Channel()
            identity={'site_id':'lab_01','gateway_id':'gateway_1'}
            task={'mode':'four_flow_v1',**fixture_module.body};plan={**identity,'run_id':task['request_id'],'kind':'workbench_stage_v1','task':task}
            stage=StageDispatcher(root/'stage.sqlite',identity,channel,owner,injector)
            try:
                stage.start({'plan':plan,'claim_id':'a'*64});deadline=time.monotonic()+15
                while time.monotonic()<deadline and stage.active is not None:
                    stage.step();time.sleep(.01)
                self.assertIsNone(stage.active,runner.status())
                events=channel.events;submitted=[data for kind,data in events if kind=='packet_submitted']
                self.assertGreaterEqual(len(submitted),4)
                self.assertEqual({v['flow_id'] for v in submitted},{'flow_1','flow_2'})
                self.assertEqual({x[0] for x in channel.reserved},{v['request_id'] for v in submitted})
                self.assertEqual(sum(kind=='destination_received' for kind,_ in events),len(submitted))
                self.assertEqual(stage.db.execute('SELECT state FROM stage').fetchone()[0],'completed')
                self.assertTrue(all(not b.enabled for b in boards.values()))
            finally:
                four.close();mobility.close();stage.close();store.close();fixture.doCleanups()
