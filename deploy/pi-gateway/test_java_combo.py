"""Actual frozen E1 Java/H2 + Pi worker with fake SSH, loopback only."""
import hashlib,json,os,socket,subprocess,sys,tempfile,time,urllib.request,urllib.error
from pathlib import Path
from remote_execution import Adapters
from remote_worker import Worker,Cloud
from tailnet_client import TailnetClient
from test_rx_journal_combo import Combo,A,B,COMMAND,IDENTITY

jar=Path(os.environ['E1_BOARD_JAR'])
assert hashlib.sha256(jar.read_bytes()).hexdigest()=='00cf34be82e2770cf911b76ea07553cf4efa65155c48bd94675e50302a41ae3a'
with socket.socket() as s:s.bind(('127.0.0.1',0));port=s.getsockname()[1]
origin='http://127.0.0.1:%d'%port
opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
def get(path):return json.load(opener.open(origin+'/api/v1/network/control'+path,timeout=3))
def post(path,value):
    r=urllib.request.Request(origin+'/api/v1/network/control'+path,data=json.dumps(value).encode(),headers={'Content-Type':'application/json'})
    return json.load(opener.open(r,timeout=4))
class Monitor:
    seq=1
    def current(self,modes):
        self.seq+=1
        return [{'mac':A,'node_number':1,'observed_age_ms':1,'observer_boot':7,'report_seq':self.seq,'lora':False,'tailscale':True},
                {'mac':B,'node_number':2,'observed_age_ms':1,'observer_boot':9,'report_seq':self.seq,'lora':False,'tailscale':True}]
    def can_execute(self,c,m):return True

with tempfile.TemporaryDirectory() as tmp:
    env=os.environ.copy()
    for k in list(env):
        if k.startswith(('NETWORK_','DB_','SPRING_','GATEWAY_','MQTT_')):env.pop(k,None)
    env.update(DB_URL='jdbc:h2:mem:rxcombo;DB_CLOSE_DELAY=-1;DB_CLOSE_ON_EXIT=FALSE',NETWORK_SITE_ID='lab_01',
               NETWORK_CONTROL_DEMO='true',NETWORK_CONTROL_SITE_ID='lab_01',NETWORK_CONTROL_GATEWAY_ID='gateway-1')
    with open(os.devnull,'wb') as out:
        java = os.environ.get('JAVA_EXE','java')
        proc=subprocess.Popen([java,'-jar',str(jar),'--server.address=127.0.0.1','--server.port='+str(port)],cwd=tmp,env=env,stdout=out,stderr=subprocess.STDOUT)
        try:
            end=time.monotonic()+55
            while True:
                if proc.poll() is not None:raise RuntimeError('Java exited before ready')
                try:get('/availability');break
                except Exception:
                    if time.monotonic()>=end:raise RuntimeError('Java startup timed out')
                    time.sleep(.3)
            fixture=Combo('test_target_lookup_validation');fixture.setUp()
            try:
                client=TailnetClient(fixture.mapping,runner=fixture.runner)
                adapters=Adapters({'tailscale':{'mapping':str(fixture.mapping),'manual_contract_verified':True,'rx_journal_enabled':True}},tailnet_factory=lambda _:client)
                monitor=Monitor();cloud=Cloud(origin,'')
                for _ in range(2):cloud.post('/gateways/gateway-1/poll?wait_ms=0',{'site_id':'lab_01','capabilities':['tailscale'],'nodes':monitor.current(['tailscale'])})
                command=post('/commands',COMMAND);assert command['state']=='queued'
                worker=Worker(fixture.base,IDENTITY,['tailscale'],cloud,adapters,monitor)
                try:
                    worker.step();worker.step();worker.step()
                    worker.db.execute("UPDATE work SET due=0 WHERE stage='observe'")
                    worker.step();worker.step()
                    result=get('/commands/'+COMMAND['request_id']+'?site_id=lab_01')
                    assert result['state']=='board_received',result
                    assert result['receipt']['schema']=='network.board_rx.v1'
                    assert result['receipt']['kind']=='rx_local' and result['receipt']['source']=='packet_events_journal'
                    assert result['source']['seq']==result['receipt']['seq']==8
                    assert fixture.wire.count('send_manual')==1
                    second=dict(COMMAND,request_id='test-unknown-1')
                    assert post('/commands',second)['state']=='queued'
                    poll=cloud.post('/gateways/gateway-1/poll?wait_ms=0',{'site_id':'lab_01','capabilities':['tailscale'],'nodes':monitor.current(['tailscale'])})
                    claim=poll['command']['claim_id'];report=worker.report(claim,'submitted','synthetic',source=result['source'])
                    cloud.post('/commands/test-unknown-1/result',report)
                    cloud.post('/commands/test-unknown-1/result',worker.report(claim,'unknown','synthetic_unknown'))
                    try:cloud.post('/commands/test-unknown-1/result',worker.report(claim,'board_received','later',receipt=result['receipt']))
                    except Exception as error:assert getattr(error,'status',None)==409
                    else:raise AssertionError('unknown was rewritten')
                    assert get('/commands/test-unknown-1?site_id=lab_01')['state']=='unknown'
                    print('PASS actual Java/H2 + Pi worker + fake SSH: board_received, one send; old unknown preserved')
                finally:worker.close()
            finally:fixture.doCleanups()
        finally:
            proc.terminate()
            try:proc.wait(timeout=8)
            except subprocess.TimeoutExpired:proc.kill();proc.wait(timeout=5)
