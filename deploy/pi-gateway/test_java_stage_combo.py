"""Frozen E1 Java/H2 + original MobilityRunner + Pi worker; fake Pi only."""
import hashlib,json,os,socket,subprocess,sys,tempfile,time,urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from stage_dispatcher import StageDispatcher
from stage_reserving_injector import StageReservingInjector
from one_owner import OneOwner,OwnedWorker
from workbench_stage_cloud import WorkbenchStageCloud
from unified_dispatcher import UnifiedDispatcher
from embedded_cloud import compose
from cloud_startup import probe as startup_probe
from remote_worker import Worker,Cloud
W=Path(__file__).resolve().parent/'local-workbench'
sys.path.insert(0,str(W));sys.path.insert(0,str(W/'tests'/'mid_baseline'))
from test_tailnet_mobility_e2050 import A,B,C,D,FakePi,script
from tools.mobile_gateway.inject import SerialInjector
from tools.mobile_gateway.mobility import MobilityRunner
from tools.mobile_gateway import mobility as mobility_module
from tools.mobile_gateway.packets import PacketStore
jar=Path(os.environ['E1_STAGE_JAR'])
assert hashlib.sha256(jar.read_bytes()).hexdigest()==os.environ['E1_STAGE_SHA']
with socket.socket() as s:s.bind(('127.0.0.1',0));port=s.getsockname()[1]
url='http://127.0.0.1:%d'%port
opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
def req(path,body=None):
    request=urllib.request.Request(url+'/api/v1/network/control'+path,data=None if body is None else json.dumps(body).encode(),headers={'Content-Type':'application/json'})
    with opener.open(request,timeout=5) as r:return json.load(r)
class Monitor:
    seq=0
    def current(self,modes):
        self.seq+=1
        return [{'mac':m,'node_number':i+1,'observer_boot':7,'report_seq':self.seq,'observed_age_ms':0,'lora':False,'tailscale':True} for i,m in enumerate((A,B,C,D))]
class Adapters:
    def available(self,modes):return modes
with tempfile.TemporaryDirectory() as tmp:
    env=os.environ.copy()
    for k in list(env):
        if k.startswith(('NETWORK_','DB_','SPRING_','GATEWAY_','MQTT_')):env.pop(k,None)
    env.update(DB_URL='jdbc:h2:mem:stagecombo;DB_CLOSE_DELAY=-1;DB_CLOSE_ON_EXIT=FALSE',NETWORK_SITE_ID='lab_01',NETWORK_CONTROL_DEMO='true',NETWORK_CONTROL_SITE_ID='lab_01',NETWORK_CONTROL_GATEWAY_ID='gateway_1',NETWORK_CONTROL_WORKBENCH_STAGE_ENABLED='true')
    with open(os.devnull,'wb') as out:
        proc=subprocess.Popen([os.environ.get('JAVA_EXE','java'),'-jar',str(jar),'--server.address=127.0.0.1','--server.port='+str(port)],cwd=tmp,env=env,stdout=out,stderr=subprocess.STDOUT)
        try:
            deadline=time.monotonic()+55
            while True:
                if proc.poll() is not None:raise RuntimeError('Java exited before ready')
                try:req('/availability');break
                except Exception:
                    if time.monotonic()>deadline:raise
                    time.sleep(.3)
            base=Path(tmp);cfg=base/'inject.json';cfg.write_text(json.dumps({'schema':'network.inject.v2','transport':'tailscale','max_payload_bytes':124}))
            pi=FakePi();pi.nodes[D]='host-d';pi.records[D]=[];pi.boots[D]=12
            injector=StageReservingInjector(SerialInjector(cfg,tailnet_factory=lambda _:pi));store=PacketStore(base/'packets.sqlite')
            runner=MobilityRunner(injector,store);cloud=Cloud(url,'');monitor=Monitor()
            identity={'site_id':'lab_01','gateway_id':'gateway_1'}
            assert startup_probe(cloud,identity)
            worker=Worker(base,identity,['tailscale'],cloud,Adapters(),monitor)
            unified=compose(SimpleNamespace(injector=injector,mobility=runner),worker,cloud,base)
            stage=unified.stage;channel=stage.channel
            for _ in range(2):cloud.post('/gateways/gateway_1/poll?wait_ms=0',{'site_id':'lab_01','capabilities':['tailscale'],'nodes':monitor.current(['tailscale'])})
            channel.poll(identity)
            task={'mode':'manual','request_id':'stage_test_01','path':[A,C,B],'payload_hex':'6869'}
            plan={**identity,'run_id':task['request_id'],'kind':'workbench_stage_v1','task':task}
            assert req('/stages',plan)['state']=='queued'
            try:
                with patch.object(mobility_module,'MANUAL_SETTLE_S',.05),patch.object(mobility_module,'MANUAL_HOLD_S',.5):
                    end=time.monotonic()+25
                    while time.monotonic()<end:
                        unified.step()
                        state=req('/stages/stage_test_01?site_id=lab_01')
                        if state['state'] in ('completed','unknown','stopped'):break
                        time.sleep(.01)
                    events=req('/stages/stage_test_01/events?site_id=lab_01&after=0')['events']
                    kinds=[e['event']['kind'] for e in events]
                    assert state['state']=='completed',(state,kinds)
                    assert all(k in kinds for k in ('phase_transitioning','phase_applied_expected','packet_submitted','destination_received','restoration_started','restoration_restored','finished')),kinds
                    assert len([c for c in pi.calls if c[1]=='send'])==1 and not pi.active
                for _ in range(2):cloud.post('/gateways/gateway_1/poll?wait_ms=0',{'site_id':'lab_01','capabilities':['tailscale'],'nodes':monitor.current(['tailscale'])})
                channel.poll(identity)
                task2={**task,'request_id':'stage_test_02'};plan2={**plan,'run_id':task2['request_id'],'task':task2}
                assert req('/stages',plan2)['state']=='queued'
                requested=False
                with patch.object(mobility_module,'MANUAL_SETTLE_S',.05),patch.object(mobility_module,'MANUAL_HOLD_S',4):
                    end=time.monotonic()+25
                    while time.monotonic()<end:
                        unified.step()
                        events2=req('/stages/stage_test_02/events?site_id=lab_01&after=0')['events']
                        if not requested and any(e['event']['kind']=='packet_submitted' for e in events2):
                            req('/stages/stage_test_02/stop',identity);requested=True
                        state2=req('/stages/stage_test_02?site_id=lab_01')
                        if state2['state'] in ('stopped','unknown'):break
                        time.sleep(.01)
                    assert requested and state2['state']=='stopped',state2
                    assert len([c for c in pi.calls if c[1]=='send'])==2 and not pi.active
                for _ in range(2):cloud.post('/gateways/gateway_1/poll?wait_ms=0',{'site_id':'lab_01','capabilities':['tailscale'],'nodes':monitor.current(['tailscale'])})
                channel.poll(identity)
                task3={'mode':'script','request_id':'stage_test_03','script':script(),'origin':A,'dst':B,'payload_hex':'6869',
                       'interval_ms':1000,'scenario':'shortcut','relay':C}
                plan3={**plan,'run_id':task3['request_id'],'task':task3}
                assert req('/stages',plan3)['state']=='queued'
                requested=False
                end=time.monotonic()+20
                while time.monotonic()<end:
                    unified.step()
                    events3=req('/stages/stage_test_03/events?site_id=lab_01&after=0')['events']
                    kinds3=[e['event']['kind'] for e in events3]
                    phases=[e['event']['data']['phase_index'] for e in events3 if e['event']['kind']=='phase_applied_expected']
                    if not requested and 1 in phases and kinds3.count('packet_submitted')>=2 and kinds3.count('destination_received')>=2:
                        req('/stages/stage_test_03/stop',identity);requested=True
                    state3=req('/stages/stage_test_03?site_id=lab_01')
                    if state3['state'] in ('stopped','unknown'):break
                    time.sleep(.01)
                assert requested and state3['state']=='stopped',(state3,phases,kinds3)
                packet_ids=[e['event']['data']['request_id'] for e in events3 if e['event']['kind']=='packet_submitted']
                assert len(packet_ids)==len(set(packet_ids)) and len(packet_ids)>=2 and not pi.active
                for _ in range(2):cloud.post('/gateways/gateway_1/poll?wait_ms=0',{'site_id':'lab_01','capabilities':['tailscale'],'nodes':monitor.current(['tailscale'])})
                channel.poll(identity)
                arrival={'name':'arrival-test','nodes':[{'id':n,'mac':m} for n,m in zip('ACB',(A,C,B))],
                         'timeline':[{'at_s':0},{'at_s':1},{'at_s':2}]}
                task4={'mode':'script','request_id':'stage_test_04','script':arrival,'origin':A,'dst':B,'payload_hex':'6869',
                       'interval_ms':1000,'scenario':'relay_arrival','relay':C,'phase_wait_ms':1000,'active_duration_ms':5000}
                plan4={**plan,'run_id':task4['request_id'],'task':task4};assert req('/stages',plan4)['state']=='queued'
                requested=False;end=time.monotonic()+20
                while time.monotonic()<end:
                    unified.step();ev=req('/stages/stage_test_04/events?site_id=lab_01&after=0')['events']
                    phases=[e['event']['data']['phase_index'] for e in ev if e['event']['kind']=='phase_applied_expected']
                    kinds4=[e['event']['kind'] for e in ev]
                    if not requested and 1 in phases and 'destination_received' in kinds4:
                        req('/stages/stage_test_04/stop',identity);requested=True
                    state4=req('/stages/stage_test_04?site_id=lab_01')
                    if state4['state'] in ('stopped','unknown'):break
                    time.sleep(.01)
                assert requested and state4['state']=='stopped',(state4,phases,kinds4)
                for _ in range(2):cloud.post('/gateways/gateway_1/poll?wait_ms=0',{'site_id':'lab_01','capabilities':['tailscale'],'nodes':monitor.current(['tailscale'])})
                channel.poll(identity)
                handover={'name':'handover-test','nodes':[{'id':n,'mac':m} for n,m in zip('ABCD',(A,B,C,D))],
                          'timeline':[{'at_s':0,'links':[['A','C',True],['C','B',True],['A','D',False],['D','B',False]]},
                                      {'at_s':1,'links':[['A','C',False],['C','B',False],['A','D',False],['D','B',False]]},
                                      {'at_s':2,'links':[['A','C',False],['C','B',False],['A','D',True],['D','B',True]]}]}
                task5={'mode':'script','request_id':'stage_test_05','script':handover,'origin':A,'dst':B,'payload_hex':'6869','interval_ms':60000,'scenario':'relay_handover'}
                plan5={**plan,'run_id':task5['request_id'],'task':task5};assert req('/stages',plan5)['state']=='queued'
                requested=False;end=time.monotonic()+20
                while time.monotonic()<end:
                    unified.step();ev=req('/stages/stage_test_05/events?site_id=lab_01&after=0')['events']
                    phases=[e['event']['data']['phase_index'] for e in ev if e['event']['kind']=='phase_applied_expected']
                    kinds5=[e['event']['kind'] for e in ev]
                    if not requested and 2 in phases and 'destination_received' in kinds5:
                        req('/stages/stage_test_05/stop',identity);requested=True
                    state5=req('/stages/stage_test_05?site_id=lab_01')
                    if state5['state'] in ('stopped','unknown'):break
                    time.sleep(.01)
                assert requested and state5['state']=='stopped',(state5,phases,kinds5)
                assert not pi.active
                print('PASS Java/H2, original MobilityRunner: manual, shortcut, arrival, handover, packet identity, matched fake-node receipts, stop and restored')
            finally:runner.close();unified.close();store.close()
        finally:
            proc.terminate()
            try:proc.wait(timeout=8)
            except subprocess.TimeoutExpired:proc.kill();proc.wait(timeout=5)
