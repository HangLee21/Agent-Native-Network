"""Loopback H2/real frozen Java, synthetic command and SQLite; no devices."""
import hashlib,json,os,socket,subprocess,tempfile,time,urllib.request
from pathlib import Path
from remote_worker import Cloud
from single_resolution import SingleResolution
from test_rx_journal_combo import A,B
from test_startup_preflight import journals
from startup_preflight import check as startup_check
import sqlite3

jar=Path(os.environ['E1_RESOLUTION_JAR'])
assert hashlib.sha256(jar.read_bytes()).hexdigest()=='a65a1d23847e8b984488ba56fbcc05977741c08768c51c3ec1e61513f85427be'
with socket.socket() as s:s.bind(('127.0.0.1',0));port=s.getsockname()[1]
url='http://127.0.0.1:'+str(port);opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
def post(path,body):
    request=urllib.request.Request(url+'/api/v1/network/control'+path,data=json.dumps(body).encode(),headers={'Content-Type':'application/json'})
    return json.load(opener.open(request,timeout=5))
with tempfile.TemporaryDirectory() as tmp:
    env=os.environ.copy()
    for k in list(env):
        if k.startswith(('NETWORK_','DB_','SPRING_','GATEWAY_','MQTT_')):env.pop(k,None)
    env.update(DB_URL='jdbc:h2:mem:resolution;DB_CLOSE_DELAY=-1;DB_CLOSE_ON_EXIT=FALSE',NETWORK_SITE_ID='lab_01',NETWORK_CONTROL_DEMO='true',NETWORK_CONTROL_SITE_ID='lab_01',NETWORK_CONTROL_GATEWAY_ID='gateway-1')
    with open(os.devnull,'wb') as out:
        proc=subprocess.Popen([os.environ.get('JAVA_EXE','java'),'-jar',str(jar),'--server.address=127.0.0.1','--server.port='+str(port)],cwd=Path(__file__).resolve().parent,env=env,stdout=out,stderr=subprocess.STDOUT)
        try:
            end=time.monotonic()+60
            while True:
                if proc.poll() is not None:raise RuntimeError('Java exited')
                try:opener.open(url+'/api/v1/network/control/availability',timeout=2);break
                except Exception:
                    if time.monotonic()>end:raise RuntimeError('Java startup timeout')
                    time.sleep(.3)
            cloud=Cloud(url,'');ident={'site_id':'lab_01','gateway_id':'gateway-1'}
            def nodes(seq):return [dict(mac=A,node_number=1,observed_age_ms=0,observer_boot=7,report_seq=seq,lora=False,tailscale=True),dict(mac=B,node_number=2,observed_age_ms=0,observer_boot=8,report_seq=seq,lora=False,tailscale=True)]
            for seq in (1,2):cloud.post('/gateways/gateway-1/poll?wait_ms=0',{'site_id':'lab_01','capabilities':['tailscale'],'nodes':nodes(seq)})
            cmd={**ident,'request_id':'fake-resolution-1','transport':'tailscale','src':A,'dst':B,'payload_hex':'aabb'}
            post('/commands',cmd)
            offered=cloud.post('/gateways/gateway-1/poll?wait_ms=0',{'site_id':'lab_01','capabilities':['tailscale'],'nodes':nodes(3)})['command']
            claim=offered.pop('claim_id');assert offered==cmd
            report={**ident,'claim_id':claim,'state':'unknown','detail':'synthetic','source':None,'receipt':None}
            cloud.post('/commands/fake-resolution-1/result',report)
            journals(Path(tmp))
            db=sqlite3.connect(str(Path(tmp)/'remote-claims.sqlite'),isolation_level=None)
            db.execute('DROP TABLE work')
            db.execute('CREATE TABLE work(request_id TEXT PRIMARY KEY,claim_id TEXT,command TEXT,stage TEXT,report TEXT)')
            db.execute('INSERT INTO work VALUES(?,?,?,?,?)',(cmd['request_id'],claim,json.dumps(cmd),'done',json.dumps(report)))
            assert startup_check(Path(tmp))['hold']
            local=SingleResolution(db,ident,cloud);assert not local.reconcile() and local.outstanding()
            post('/commands/fake-resolution-1/resolve',{**ident,'external_quiescence_verified':True,'evidence_ref':'fixture-1','note':'fake only'})
            assert local.reconcile() and not local.outstanding()
            assert json.loads(db.execute('SELECT report FROM work').fetchone()[0])['state']=='unknown'
            assert not SingleResolution(db,ident,None).outstanding()
            assert startup_check(Path(tmp))['hold'] # old report remains unknown; guard acquired before it is reconciled on restart
            db.close();print('PASS: real Java/H2 and fake Pi state, unreviewed blocks, reviewed persists, unknown retained')
        finally:
            proc.terminate()
            try:proc.wait(timeout=8)
            except subprocess.TimeoutExpired:proc.kill();proc.wait(timeout=5)
