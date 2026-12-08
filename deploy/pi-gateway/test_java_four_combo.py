"""Frozen E1 + embedded worker + original phase_demo, fake controllers only."""
import hashlib,json,os,socket,subprocess,sys,tempfile,time,urllib.request
from pathlib import Path
from types import SimpleNamespace
from remote_worker import Worker,Cloud
from stage_reserving_injector import StageReservingInjector
from embedded_cloud import compose
W=Path(__file__).resolve().parent/'local-workbench'
sys.path.insert(0,str(W));sys.path.insert(0,str(W/'tests'/'mid_baseline'))
import test_phase_integration_m077 as fixture_module
from tools.mobile_gateway.inject import SerialInjector
from tools.mobile_gateway.mobility import MobilityRunner
from tools.mobile_gateway.packets import PacketStore
jar=Path(os.environ['E1_STAGE_JAR']);assert hashlib.sha256(jar.read_bytes()).hexdigest()==os.environ['E1_STAGE_SHA']
with socket.socket() as s:s.bind(('127.0.0.1',0));port=s.getsockname()[1]
url='http://127.0.0.1:%d'%port;opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
def req(path,body=None):
    request=urllib.request.Request(url+'/api/v1/network/control'+path,data=None if body is None else json.dumps(body).encode(),headers={'Content-Type':'application/json'})
    with opener.open(request,timeout=5) as r:return json.load(r)
class Monitor:
    seq=0
    def current(self,modes):
        self.seq+=1
        return [{'mac':m,'node_number':i+1,'observer_boot':7,'report_seq':self.seq,'observed_age_ms':0,'lora':False,'tailscale':True} for i,m in enumerate(fixture_module.macs)]
class Adapters:
    def available(self,modes):return modes
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    env=os.environ.copy()
    for k in list(env):
        if k.startswith(('NETWORK_','DB_','SPRING_','GATEWAY_','MQTT_')):env.pop(k,None)
    env.update(DB_URL='jdbc:h2:mem:fourcombo;DB_CLOSE_DELAY=-1;DB_CLOSE_ON_EXIT=FALSE',NETWORK_SITE_ID='lab_01',NETWORK_CONTROL_DEMO='true',NETWORK_CONTROL_SITE_ID='lab_01',NETWORK_CONTROL_GATEWAY_ID='gateway_1',NETWORK_CONTROL_WORKBENCH_STAGE_ENABLED='true')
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
            base=Path(tmp);fixture=fixture_module.Tests();boards,controllers,client=fixture.fixture(tmp)
            client.nodes={m:'fake' for m in fixture_module.macs}
            cfg=base/'inject.json';cfg.write_text(json.dumps({'schema':'network.inject.v2','transport':'tailscale','max_payload_bytes':124}))
            injector=StageReservingInjector(SerialInjector(cfg,tailnet_factory=lambda _:client));store=PacketStore(base/'packets.sqlite')
            runner=MobilityRunner(injector,store);cloud=Cloud(url,'');monitor=Monitor();identity={'site_id':'lab_01','gateway_id':'gateway_1'}
            worker=Worker(base,identity,['tailscale'],cloud,Adapters(),monitor)
            unified=compose(SimpleNamespace(injector=injector,mobility=runner),worker,cloud,base,enable_four=True);channel=unified.stage.channel
            try:
                for _ in range(2):cloud.post('/gateways/gateway_1/poll?wait_ms=0',{'site_id':'lab_01','capabilities':['tailscale'],'nodes':monitor.current(['tailscale'])})
                channel.poll(identity)
                task={'mode':'four_flow_v1',**fixture_module.body};plan={**identity,'run_id':task['request_id'],'kind':'workbench_stage_v1','task':task}
                assert req('/stages',plan)['state']=='queued'
                deadline=time.monotonic()+30
                while time.monotonic()<deadline:
                    unified.step();state=req('/stages/'+task['request_id']+'?site_id=lab_01')
                    if state['state'] in ('completed','unknown','stopped'):break
                    time.sleep(.01)
                events=req('/stages/'+task['request_id']+'/events?site_id=lab_01&after=0')['events']
                kinds=[e['event']['kind'] for e in events]
                assert state['state']=='completed',(state,kinds)
                packets=[e['event']['data'] for e in events if e['event']['kind']=='packet_submitted']
                assert len(packets)>=4 and {p['flow_id'] for p in packets}=={'flow_1','flow_2'}
                assert len({p['request_id'] for p in packets})==len(packets)
                assert kinds.count('destination_received')==len(packets) and not any(b.enabled for b in boards.values())
                print('PASS Java/H2 + embedded worker + original four-node phase engine: two flows, two phases, distinct packets, matched receipts and restored; fake controllers')
            finally:
                unified.stage.runner.four.close();runner.close();unified.close();store.close();fixture.doCleanups()
        finally:
            proc.terminate()
            try:proc.wait(timeout=8)
            except subprocess.TimeoutExpired:proc.kill();proc.wait(timeout=5)
