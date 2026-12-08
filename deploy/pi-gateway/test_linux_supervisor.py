"""Linux-only independent supervisor startup using empty fake local state.

No device mapping, no real service, no network other than temporary loopback.
"""
import json,os,shutil,signal,socket,subprocess,sys,tempfile,time,unittest,urllib.request
import threading
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
HERE=Path(__file__).resolve().parent
def clean_env():
 env=os.environ.copy()
 for key in list(env):
  if key.startswith(('WORKBENCH_','LOCAL_WORKBENCH_','NETWORK_','EMBEDDED_')):env.pop(key,None)
 return env
@unittest.skipUnless(os.name=='posix','Linux/POSIX test')
class LinuxSupervisor(unittest.TestCase):
 def test_reuseaddr_allows_clean_listener_rebind_but_not_live_takeover(self):
  with socket.socket() as server:
   server.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1);server.bind(('127.0.0.1',0));server.listen();address=server.getsockname()
   with socket.socket() as competing:
    competing.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
    with self.assertRaises(OSError):competing.bind(address)
   with socket.socket() as client:
    client.connect(address);accepted,_=server.accept()
    with accepted:accepted.shutdown(socket.SHUT_WR);client.recv(1)
  with socket.socket() as reopened:
   reopened.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1);reopened.bind(address)
 def wait_health(self,port,wanted,proc):
  opener=urllib.request.build_opener(urllib.request.ProxyHandler({}));end=time.monotonic()+30
  while time.monotonic()<end:
   if proc.poll() is not None:self.fail('supervisor exited')
   try:
    with opener.open('http://127.0.0.1:%d/api/v1/embedded-cloud/health'%port,timeout=.5) as r:value=json.load(r)
    if value.get('state')==wanted:return value
   except Exception:pass
   time.sleep(.1)
  self.fail('cloud health did not reach '+wanted)
 def stop_process(self,proc):
  if proc.poll() is None:proc.send_signal(signal.SIGTERM)
  try:proc.wait(timeout=20)
  except subprocess.TimeoutExpired:proc.kill();proc.wait(timeout=5)
 def fixture(self,root):
  target=root/'workbench'
  subprocess.run([sys.executable,'-B',str(HERE/'local-workbench/install.py'),'--target',str(target)],check=True,stdout=subprocess.DEVNULL)
  cloud=root/'cloud';cloud.mkdir(mode=0o700);state=target/'state'
  ports=[]
  for _ in range(4):
   with socket.socket() as s:s.bind(('127.0.0.1',0));ports.append(s.getsockname()[1])
  if len(set(ports))!=4:self.skipTest('ephemeral port collision')
  settings=dict(zip(('ui_port','studio_port','demo_port','topology_port'),ports));(state/'settings.json').write_text(json.dumps(settings))
  config={'server_url':'http://127.0.0.1:1','demo_http':True,'embedded_workbench_enabled':True,
          'site_id':'lab_01','gateway_id':'test_gateway','state_dir':str(cloud),'topology_http_port':ports[3],
          'capabilities':['tailscale'],'two_source_once_enabled':False,'four_flow_enabled':False,
          'tailscale':{'mapping':str(state/'tailnet-control.json'),'manual_contract_verified':False},'lora':{'enabled':False}}
  config_path=root/'cloud.json';config_path.write_text(json.dumps(config));os.chmod(config_path,0o600)
  # These are independent synthetic, complete journals, never field state.
  from remote_worker import Worker,demo_identity
  import sqlite3
  demo_identity(config,cloud)
  worker=Worker(cloud,{'site_id':'lab_01','gateway_id':'test_gateway'},[],None,None,None);worker.close()
  db=sqlite3.connect(str(cloud/'remote-workbench-stage.sqlite'))
  db.executescript('CREATE TABLE stage(id TEXT PRIMARY KEY,plan TEXT NOT NULL,claim TEXT NOT NULL,local_id TEXT,state TEXT NOT NULL);'
                   'CREATE TABLE stage_events(id TEXT,seq INTEGER,kind TEXT,data TEXT,ack INTEGER);'
                   'CREATE TABLE stage_packets(id TEXT,packet TEXT,state TEXT);');db.close()
  command=[sys.executable,'-B',str(HERE/'embedded_workbench_run.py'),'--workbench-root',str(target),
           '--cloud-config',str(config_path),'--workbench-state',str(state),'--bind-existing-state']
  return target,cloud,state,settings,command
 def test_real_supervisor_starts_and_second_instance_is_excluded(self):
  if not shutil.which('node'):self.skipTest('Node is required')
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);target,cloud,state,settings,cmd=self.fixture(root)
   proc=subprocess.Popen(cmd,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env=clean_env())
   try:
    end=time.monotonic()+25;opener=urllib.request.build_opener(urllib.request.ProxyHandler({}));ready=False
    while time.monotonic()<end:
     if proc.poll() is not None:self.fail('supervisor exited before readiness')
     try:
      with opener.open('http://127.0.0.1:%d/__local_workbench_ready'%settings['ui_port'],timeout=.5) as r:ready=json.load(r).get('role')=='ui'
      if ready:break
     except Exception:time.sleep(.1)
    self.assertTrue(ready)
    health=self.wait_health(settings['studio_port'],'unavailable',proc)
    self.assertIsNone(health['last_contact_age_ms'])
    other=subprocess.run(cmd,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10,env=clean_env())
    self.assertNotEqual(other.returncode,0)
    self.assertTrue((cloud/'embedded-state-binding.json').is_file())
    self.assertFalse((state/'control-guard.pending').exists())
   finally:
    self.stop_process(proc)
 def test_occupied_studio_port_cannot_start_cloud_worker(self):
  if not shutil.which('node'):self.skipTest('Node is required')
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);target,cloud,state,settings,cmd=self.fixture(root)
   with socket.socket() as occupied:
    occupied.bind(('127.0.0.1',settings['studio_port']));occupied.listen()
    proc=subprocess.run(cmd,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=20,env=clean_env())
   self.assertNotEqual(proc.returncode,0)
   self.assertTrue((cloud/'remote-claims.sqlite').is_file())
 def test_invalid_cloud_initialization_is_explicitly_failed(self):
  if not shutil.which('node'):self.skipTest('Node is required')
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);target,cloud,state,settings,cmd=self.fixture(root)
   cfg=root/'cloud.json';value=json.loads(cfg.read_text());value['four_flow_enabled']='invalid';cfg.write_text(json.dumps(value));os.chmod(cfg,0o600)
   proc=subprocess.Popen(cmd,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env=clean_env())
   try:
    health=self.wait_health(settings['studio_port'],'failed',proc)
    self.assertIsNone(health['last_contact_age_ms']);self.assertTrue((cloud/'remote-claims.sqlite').is_file())
   finally:self.stop_process(proc)
 def test_real_supervisor_rejects_unsafe_existing_journals_before_listening(self):
  if not shutil.which('node'):self.skipTest('Node is required')
  import sqlite3
  from startup_preflight import NAMES
  cases=[('done_invalid','done','{"state":"submitted"}'),('execute','execute',None),('report','report',None),('observe','observe',None),('bad_report','done','broken'),('corrupt','done',None),('missing','done',None)]
  for label,stage,report in cases:
   with self.subTest(case=label),tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp);target,cloud,state,settings,cmd=self.fixture(root)
    if label=='corrupt':(cloud/NAMES[1]).write_bytes(b'broken sqlite')
    elif label=='missing':(cloud/NAMES[1]).unlink()
    else:
     db=sqlite3.connect(str(cloud/NAMES[0]));db.execute('INSERT INTO work(request_id,claim_id,command,stage,report) VALUES(?,?,?,?,?)',('synthetic','a'*64,'{}',stage,report));db.commit();db.close()
    proc=subprocess.run(cmd,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=30,env=clean_env())
    self.assertNotEqual(proc.returncode,0)
    with socket.socket() as sock:
     sock.settimeout(.2);self.assertNotEqual(sock.connect_ex(('127.0.0.1',settings['studio_port'])),0)
    self.assertFalse((state/'control-guard.pending').exists())
 def test_real_supervisor_holds_unknown_before_offline_cloud_init(self):
  if not shutil.which('node'):self.skipTest('Node is required')
  import http.client,sqlite3
  from startup_preflight import NAMES
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);target,cloud,state,settings,cmd=self.fixture(root)
   ident={'site_id':'lab_01','gateway_id':'test_gateway'}
   command={**ident,'request_id':'synthetic','transport':'tailscale','src':'02:00:00:00:00:01','dst':'02:00:00:00:00:02','payload_hex':'01'}
   report={**ident,'claim_id':'a'*64,'state':'unknown','detail':'fake','source':None,'receipt':None}
   db=sqlite3.connect(str(cloud/NAMES[0]));db.execute('INSERT INTO work(request_id,claim_id,command,stage,report) VALUES(?,?,?,?,?)',('synthetic','a'*64,json.dumps(command),'done',json.dumps(report)));db.commit();db.close()
   proc=subprocess.Popen(cmd,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env=clean_env())
   try:
    self.wait_health(settings['studio_port'],'unavailable',proc)
    self.assertTrue((state/'control-guard.pending').exists())
    port=settings['studio_port'];conn=http.client.HTTPConnection('127.0.0.1',port,timeout=4)
    try:
     body=json.dumps({'origin':'02:00:00:00:00:01','dst':'02:00:00:00:00:02','payload_hex':'01','request_id':'fake-guard-1'})
     conn.request('POST','/api/v1/inject',body,{'Origin':'http://127.0.0.1:%d'%port,'Content-Type':'application/json'})
     response=conn.getresponse();data=json.loads(response.read());self.assertNotEqual(response.status,200);self.assertIn('busy',str(data).lower())
    finally:conn.close()
   finally:self.stop_process(proc)
 def test_restart_reuses_original_state_and_confirms_real_empty_poll(self):
  if not shutil.which('node'):self.skipTest('Node is required')
  class Handler(BaseHTTPRequestHandler):
   calls=0
   def log_message(self,*args):pass
   def do_POST(self):
    type(self).calls+=1;length=int(self.headers.get('Content-Length','0'));body=json.loads(self.rfile.read(length))
    if body.get('capabilities')!=[] or body.get('nodes')!=[]:self.send_error(400);return
    raw=b'{"command":null}';self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
  server=ThreadingHTTPServer(('127.0.0.1',0),Handler);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
  try:
   with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp);target,cloud,state,settings,cmd=self.fixture(root)
    cfg=root/'cloud.json';value=json.loads(cfg.read_text());value['server_url']='http://127.0.0.1:%d'%server.server_port;cfg.write_text(json.dumps(value));os.chmod(cfg,0o600)
    proc=subprocess.Popen(cmd,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,env=clean_env())
    try:
     self.wait_health(settings['studio_port'],'online',proc)
     self.assertTrue((cloud/'remote-claims.sqlite').is_file(),'online must mean worker constructed')
    finally:self.stop_process(proc)
    error=proc.stderr.read().decode('utf8','replace');proc.stderr.close();self.assertEqual(proc.returncode,0,error);self.assertNotIn('ProgrammingError',error)
    binding=(cloud/'embedded-state-binding.json').read_bytes()
    second=[x for x in cmd if x!='--bind-existing-state']
    proc=subprocess.Popen(second,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,env=clean_env())
    try:
     self.wait_health(settings['studio_port'],'online',proc)
     self.assertTrue((cloud/'remote-claims.sqlite').is_file(),'worker must reopen original state')
    finally:self.stop_process(proc)
    error=proc.stderr.read().decode('utf8','replace');proc.stderr.close();self.assertEqual(proc.returncode,0,error);self.assertNotIn('ProgrammingError',error)
    self.assertEqual((cloud/'embedded-state-binding.json').read_bytes(),binding)
    self.assertGreaterEqual(Handler.calls,2)
  finally:server.shutdown();server.server_close();thread.join(3)
