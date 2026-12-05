"""Offline release checks: isolated state and synthetic loopback only."""
import contextlib, json, os, shutil, socket, subprocess, sys, tempfile, threading, time, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT=Path(__file__).resolve().parents[3]
class Receiver(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def do_POST(self):
        value=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.server.requests.append((self.path,self.headers.get('Authorization'),value))
        ids=[item['packet_id'] for item in value['packets']]
        body=json.dumps({'schema':'network.packets.ack.v1','site_id':value['site_id'],'packet_ids':ids if self.server.complete else []}).encode()
        self.send_response(200);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)

class Release(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='network-release-');self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)/'checkout';self.root.mkdir()
        shutil.copytree(ROOT/'tools',self.root/'tools',ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
        self.env=os.environ.copy()
        for k in tuple(self.env):
            if k.startswith('NETWORK_') or k in ('PYTHONPATH','PYTHONHOME'):self.env.pop(k,None)
        self.env['PYTHONDONTWRITEBYTECODE']='1'
    def cmd(self,*args):
        return subprocess.run([sys.executable,'-B',*args],cwd=self.root,env=self.env,capture_output=True,text=True,encoding='utf8',timeout=20)
    def server(self):
        server=ThreadingHTTPServer(('127.0.0.1',0),Receiver);server.requests=[];server.complete=True
        t=threading.Thread(target=server.serve_forever,daemon=True);t.start()
        self.addCleanup(lambda:(server.shutdown(),server.server_close(),t.join(2)))
        return server
    def fixture_db(self,db=None):
        db=db or self.root/'data.sqlite'
        code="from tools.mobile_gateway.packets import PacketStore; s=PacketStore(%r); s.add(dict(origin='02:00:00:00:00:01',origin_boot=1,seq=7,dst='02:00:00:00:00:02',kind='source_submitted',payload_hex='abcd',record_cursor=1),'02:00:00:00:00:01');s.close()"%str(db)
        result=self.cmd('-c',code);self.assertEqual(result.returncode,0,result.stderr);return db
    def test_import_and_cli_without_existing_db(self):
        result=self.cmd('-c','import tools.mobile_gateway.studio,tools.mobile_gateway.launch; print("ok")')
        self.assertEqual(result.returncode,0,result.stderr)
        missing=self.root/'missing.sqlite';self.env.update(NETWORK_SERVER_URL='http://127.0.0.1:12345',NETWORK_SITE_ID='test-site',NETWORK_TOKEN='test-token')
        result=self.cmd('-m','tools.mobile_gateway.upload','--db',str(missing),'--once')
        self.assertNotEqual(result.returncode,0);self.assertFalse(missing.exists())
    def test_nonportable_file_token_does_not_start_upload(self):
        db=self.fixture_db()
        self.root.joinpath('.env').write_text('NETWORK_SERVER_URL=http://127.0.0.1:12345\nNETWORK_SITE_ID=test-site\nNETWORK_TOKEN=bad\\value\n',encoding='utf8')
        result=self.cmd('-m','tools.mobile_gateway.upload','--db',str(db),'--once')
        self.assertNotEqual(result.returncode,0);self.assertIn('NETWORK_TOKEN',result.stderr)
        self.assertNotIn('bad\\value',result.stderr)
    def test_single_env_upload_ack_and_incomplete_ack(self):
        server=self.server();self.root.joinpath('.env').write_text('NETWORK_SERVER_URL=http://127.0.0.1:%d\nNETWORK_SITE_ID=test-site\nNETWORK_TOKEN=test-token\n'%server.server_port,encoding='utf8')
        db=self.fixture_db();server.complete=False
        bad=self.cmd('-m','tools.mobile_gateway.upload','--db',str(db),'--once');self.assertEqual(bad.returncode,1,bad.stderr)
        import sqlite3
        with contextlib.closing(sqlite3.connect(db)) as conn:
            self.assertEqual(conn.execute('select count(*) from upload_outbox where uploaded_at is null').fetchone()[0],1)
            conn.execute('update upload_outbox set next_try_at=0');conn.commit()
        server.complete=True;good=self.cmd('-m','tools.mobile_gateway.upload','--db',str(db),'--once')
        self.assertEqual(good.returncode,0,good.stderr);self.assertEqual(json.loads(good.stdout)['result'],'uploaded')
        self.assertEqual(server.requests[-1][0],'/api/v1/network/ingest/batches');self.assertEqual(server.requests[-1][1],'Bearer test-token')
        self.assertEqual(server.requests[-1][2]['schema'],'network.packets.v1')
        with contextlib.closing(sqlite3.connect(db)) as conn:self.assertEqual(conn.execute('select count(*) from upload_outbox where uploaded_at is not null').fetchone()[0],1)
    def test_guard_and_legacy_pc_injection_excluded(self):
        code="""from tools.mobile_gateway.packets import PacketStore
s=PacketStore('test.sqlite')
a=('request-001','02:00:00:00:00:01','02:00:00:00:00:02','a'*64,1)
assert s.claim_injection(*a)[0]=='claimed'
assert s.claim_injection(*a)[0]=='existing'
assert s.claim_injection(a[0],a[1],a[2],'b'*64,1)[0]=='conflict'
record=dict(origin=a[1],origin_boot=1,seq=1,dst=a[2],kind='source_submitted',payload_hex='ab',record_cursor=1)
assert s.add(record,a[1],source='pc_injection')
assert len(s.pending_upload())==0
record['seq']=2
assert s.add(record,a[1],source='board_RAM')
assert len(s.pending_upload())==1
s.close()
"""
        result=self.cmd('-c',code);self.assertEqual(result.returncode,0,result.stderr)
    def test_studio_worker_reads_same_env_and_uploads_fixture(self):
        from urllib.request import urlopen
        server=self.server();self.root.joinpath('.env').write_text('NETWORK_SERVER_URL=http://127.0.0.1:%d\nNETWORK_SITE_ID=test-site\nNETWORK_TOKEN=test-token\n'%server.server_port,encoding='utf8')
        state=self.root/'state';state.mkdir();self.fixture_db(state/'packets.sqlite3')
        sockets=[socket.socket() for _ in range(3)]
        for sock in sockets:sock.bind(('127.0.0.1',0))
        port,pc_port,topology_port=[sock.getsockname()[1] for sock in sockets]
        for sock in sockets:sock.close()
        stop=state/'stop'
        proc=subprocess.Popen([sys.executable,'-B','-m','tools.mobile_gateway.launch','--state-dir',str(state),'--port',str(port),'--pc-port',str(pc_port),'--topology-port',str(topology_port),'--stop-file',str(stop)],cwd=self.root,env=self.env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf8')
        try:
            deadline=time.monotonic()+10;status=None
            while time.monotonic()<deadline and proc.poll() is None:
                try:
                    with urlopen('http://127.0.0.1:%d/api/v1/upload/status'%port,timeout=.3) as response:status=json.load(response)
                    if status.get('uploaded')==1:break
                except OSError:pass
                time.sleep(.1)
            if proc.poll() is not None:
                out,err=proc.communicate();self.fail('service exited: '+err[-4000:])
            self.assertIsNotNone(status);self.assertTrue(status['configured']);self.assertTrue(status['worker_running']);self.assertEqual(status['uploaded'],1)
            self.assertNotIn('test-token',json.dumps(status));self.assertEqual(len(server.requests),1)
            stop.touch();out,err=proc.communicate(timeout=8);self.assertEqual(proc.returncode,0,err)
        finally:
            if proc.poll() is None:proc.kill()
            proc.communicate()
    def test_tailscale_manual_send_guard_and_no_legacy_fallback(self):
        code="""import json,tempfile
from pathlib import Path
from tools.mobile_gateway.inject import SerialInjector,InjectError
from tools.mobile_gateway.tailnet import TailnetError
A='02:00:00:00:00:01';B='02:00:00:00:00:02'
class Pi:
 def __init__(self):self.nodes={A:'example-a',B:'example-b'};self.calls=[];self.reject=False
 def call(self,mac,cmd,args,rid,*,timeout=None):
  self.calls.append(cmd)
  if self.reject:raise TailnetError('remote rejected: invalid_or_unsupported_command')
  return dict(ok=True,cmd='send',origin=A,dst=B,packet_seq=1,origin_boot=9)
with tempfile.TemporaryDirectory() as tmp:
 p=Path(tmp)/'inject.json';p.write_text(json.dumps(dict(schema='network.inject.v2',transport='tailscale')))
 pi=Pi();injector=SerialInjector(p,tailnet_factory=lambda _:pi)
 result=injector.send(A,B,'abcd','request-1234')
 assert result['accepted'] and result['delivery_status']=='destination_unconfirmed' and pi.calls==['send_manual']
 pi.reject=True
 try:injector.send(A,B,'abcd','request-1235');raise AssertionError('expected rejection')
 except InjectError:pass
 assert pi.calls==['send_manual','send_manual']
"""
        result=self.cmd('-c',code);self.assertEqual(result.returncode,0,result.stderr)
    def test_http_blocks_mobility_but_ordinary_packet_remains_idempotent(self):
        code="""import hashlib,http.client,json,tempfile,threading
from pathlib import Path
from tools.mobile_gateway.studio import Studio,StudioHandler
from tools.mobile_gateway.server import Gateway
from tools.mobile_gateway.inject import SerialInjector
A='02:00:00:00:00:01';B='02:00:00:00:00:02';calls=[]
with tempfile.TemporaryDirectory() as tmp:
 root=Path(tmp);out=root/'out';out.mkdir()
 injector=SerialInjector(root/'absent.json')
 def send(origin,dst,payload,rid):
  calls.append((origin,dst,payload,rid))
  return dict(accepted=True,transport='uart',origin=origin,dst=dst,origin_boot=9,seq=7,records=[],request_id=rid,payload_sha256=hashlib.sha256(bytes.fromhex(payload)).hexdigest())
 injector.send=send
 state=Studio(out,65534,packets_db=root/'packets.sqlite',injector=injector)
 server=Gateway(('127.0.0.1',0),state,root);server.RequestHandlerClass=StudioHandler
 thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start();port=server.server_port
 def request(method,path,body=None):
  conn=http.client.HTTPConnection('127.0.0.1',port,timeout=3)
  payload=json.dumps(body).encode() if body is not None else None
  headers={'Origin':'http://127.0.0.1:%d'%port,'Content-Type':'application/json'}
  try:
   conn.request(method,path,body=payload,headers=headers);response=conn.getresponse();return response.status,json.loads(response.read())
  finally:conn.close()
 try:
  for path in ('/api/v1/mobility','/api/v1/mobility/status','/api/v1/mobility/runs/'+'a'*32):
   assert request('GET',path)[0]==404,path
  for path in ('/api/v1/mobility/start','/api/v1/mobility/stop','/api/v1/mobility/anything'):
   assert request('POST',path,{'script':{}})[0]==404,path
  assert request('GET','/api/v1/upload/status')[0]==200
  assert request('GET','/api/v1/capture/status')[0]==200
  assert request('GET','/api/v1/inject/status')[0]==200
  packet=dict(origin=A,dst=B,payload_hex='abcd',request_id='request-1234')
  status,value=request('POST','/api/v1/inject',packet)
  assert status==200 and value['ok'] and value['result']['accepted']
  assert request('POST','/api/v1/inject',packet)[0]==200 and len(calls)==1
  assert request('POST','/api/v1/inject',dict(packet,payload_hex='abce'))[0]==409 and len(calls)==1
 finally:
  server.shutdown();server.server_close();thread.join(3);state.close()
"""
        result=self.cmd('-c',code);self.assertEqual(result.returncode,0,result.stderr)
        for module in ('mobility.py','mobility_receipts.py','tailnet_live.py'):
            self.assertFalse((self.root/'tools/mobile_gateway'/module).exists())
    def test_clean_start_and_stop_without_devices(self):
        from urllib.request import urlopen
        sockets=[socket.socket() for _ in range(3)]
        for sock in sockets:sock.bind(('127.0.0.1',0))
        port,pc_port,topology_port=[sock.getsockname()[1] for sock in sockets]
        for sock in sockets:sock.close()
        state=self.root/'state';stop=state/'stop'
        process=subprocess.Popen([sys.executable,'-B','-m','tools.mobile_gateway.launch','--state-dir',str(state),'--port',str(port),'--pc-port',str(pc_port),'--topology-port',str(topology_port),'--stop-file',str(stop)],cwd=self.root,env=self.env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf8')
        try:
            deadline=time.monotonic()+10;status=None
            while time.monotonic()<deadline and process.poll() is None:
                try:
                    with urlopen('http://127.0.0.1:%d/api/v1/upload/status'%port,timeout=.3) as response:status=json.load(response)
                    break
                except OSError:time.sleep(.1)
            if status is None and process.poll() is not None:
                out,err=process.communicate();self.fail('service exited: '+err[-4000:])
            self.assertIsNotNone(status,'service did not start');self.assertFalse(status['configured']);self.assertFalse(status['worker_running'])
            stop.touch();out,err=process.communicate(timeout=8);self.assertEqual(process.returncode,0,err)
            self.assertTrue((state/'packets.sqlite3').is_file());self.assertFalse((self.root/'data').exists())
        finally:
            if process.poll() is None:process.kill()
            process.communicate()
if __name__=='__main__':unittest.main()
