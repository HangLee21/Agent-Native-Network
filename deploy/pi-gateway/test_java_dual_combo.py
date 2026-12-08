"""Loopback Java/H2 plus real Pi worker; synthetic nodes only. Set E1_DUAL_JAR and E1_DUAL_SHA."""
import hashlib, json, os, socket, subprocess, tempfile, threading, time, urllib.request, urllib.error
from pathlib import Path
from remote_worker import Worker, Cloud
from dual_cloud import DualCloud
from test_two_source_once import RUN, FLOW1, FLOW2, IDENTITY, Adapters
jar=Path(os.environ['E1_DUAL_JAR'])
assert hashlib.sha256(jar.read_bytes()).hexdigest()==os.environ['E1_DUAL_SHA']
with socket.socket() as s:
    s.bind(('127.0.0.1',0));port=s.getsockname()[1]
url='http://127.0.0.1:%d'%port
opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
def req(path, body=None):
    request=urllib.request.Request(url+'/api/v1/network/control'+path,
        data=None if body is None else json.dumps(body).encode(),headers={'Content-Type':'application/json'})
    with opener.open(request,timeout=5) as r:return json.load(r)
class Monitor:
    seq=0
    def current(self,modes):
        self.seq+=1
        return [{'mac':mac,'node_number':i+1,'observer_boot':7,'report_seq':self.seq,'observed_age_ms':0,'lora':False,'tailscale':True}
                for i,mac in enumerate((FLOW1['src'],FLOW1['dst'],FLOW2['src'],FLOW2['dst']))]
    def can_execute(self,*_):return True
class Mixed(Adapters):
    def destination_receipt(self,cmd,result,diagnostics=None,deadline=None):
        if cmd['request_id']==FLOW1['request_id']:
            diagnostics['retryable']=True;return None
        return super().destination_receipt(cmd,result,diagnostics,deadline)
    def journal_observation(self,cmd,result,deadline=None):
        return ({'kind':'rx_local','source':'packet_events_journal','observer':cmd['dst'],'observer_boot':55,
                 'origin':cmd['src'],'origin_boot':result['origin_boot'],'seq':result['packet_seq'],
                 'dst':cmd['dst'],'payload_hex':cmd['payload_hex'],'session':'a'*32,'ordinal':1,'received_unix_ms':1},None)
class LostAck:
    dropped=False
    def __init__(self,channel):self.channel=channel
    def poll(self,*a):return self.channel.poll(*a)
    def resolution(self,*a):return self.channel.resolution(*a)
    def event(self,*a):
        result=self.channel.event(*a)
        if result and not self.dropped:self.dropped=True;raise OSError('synthetic lost committed acknowledgement')
        return result
with tempfile.TemporaryDirectory() as tmp:
    env=os.environ.copy()
    for k in list(env):
        if k.startswith(('NETWORK_','DB_','SPRING_','GATEWAY_','MQTT_')):env.pop(k,None)
    env.update(DB_URL='jdbc:h2:mem:dualcombo;DB_CLOSE_DELAY=-1;DB_CLOSE_ON_EXIT=FALSE',NETWORK_SITE_ID='lab_01',
               NETWORK_CONTROL_DEMO='true',NETWORK_CONTROL_SITE_ID='lab_01',NETWORK_CONTROL_GATEWAY_ID='gw_test',
               NETWORK_CONTROL_TWO_SOURCE_ONCE_ENABLED='true')
    with open(os.devnull,'wb') as out:
        proc=subprocess.Popen([os.environ.get('JAVA_EXE','java'),'-jar',str(jar),'--server.address=127.0.0.1',
                               '--server.port='+str(port)],cwd=tmp,env=env,stdout=out,stderr=subprocess.STDOUT)
        try:
            deadline=time.monotonic()+55
            while True:
                if proc.poll() is not None:raise RuntimeError('Java exited before ready')
                try:req('/availability');break
                except Exception:
                    if time.monotonic()>deadline:raise
                    time.sleep(.3)
            cloud=Cloud(url,'');monitor=Monitor();adapter=Mixed();channel=LostAck(DualCloud(cloud))
            for _ in range(2):cloud.post('/gateways/gw_test/poll?wait_ms=0',{'site_id':'lab_01','capabilities':['tailscale'],'nodes':monitor.current(['tailscale'])})
            channel.poll(IDENTITY,['tailscale'],monitor.current(['tailscale']))
            assert req('/runs',RUN)['state']=='queued'
            single={**IDENTITY,'transport':'tailscale','request_id':'packet_new',
                    **{k:FLOW1[k] for k in ('src','dst','payload_hex')}}
            try:req('/commands',single)
            except urllib.error.HTTPError as e:assert e.code==409
            else:raise AssertionError('single accepted during active dual run')
            worker=Worker(Path(tmp),IDENTITY,['tailscale'],cloud,adapter,monitor,run_channel=channel)
            try:
                worker.step()
                for _ in range(40):
                    try:worker.step()
                    except OSError as e:assert 'synthetic lost' in str(e)
                    if worker.scenarios.next_delivery() is None:break
                result=req('/runs/'+RUN['run_id']+'?site_id=lab_01')
                events=req('/runs/'+RUN['run_id']+'/events?site_id=lab_01&after=0')['events']
                kinds=[x['event']['kind'] for x in events]
                assert result['state']=='completed',result
                assert kinds.count('source_accepted')==2 and kinds.count('board_received')==1 and kinds.count('destination_received')==1,kinds
                assert sorted(adapter.sent)==['packet_001','packet_002'] and channel.dropped
                try:req('/commands',{**single,'request_id':FLOW1['request_id']})
                except urllib.error.HTTPError as e:assert e.code==409
                else:raise AssertionError('dual packet id reused as single')
                assert req('/commands',single)['state']=='queued'
                print('PASS Java/H2 and Pi: concurrent two sends, distinct receipts, lost event acknowledgement, single exclusion and ID reuse; simulated nodes')
            finally:worker.close()
        finally:
            proc.terminate()
            try:proc.wait(timeout=8)
            except subprocess.TimeoutExpired:proc.kill();proc.wait(timeout=5)
