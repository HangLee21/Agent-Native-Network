"""E2-047: isolated local-only uploader, durable retries and CLI."""
import json
import os
from pathlib import Path
import socket
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.mobile_gateway.packets import PacketStore
from tools.mobile_gateway.upload import PacketUploader, _configuration
from tools.mobile_gateway.studio import Studio, StudioHandler
from tools.mobile_gateway.server import Gateway

A, B = '02:00:00:00:00:01', '02:00:00:00:00:02'

def add(store, seq):
    store.add(dict(origin=A, origin_boot=7, seq=seq, dst=B, kind='source_submitted',
                   payload_hex='6869', record_cursor=seq), A, observed_at=1000+seq)

class MockIngest(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    def log_message(self, *args): pass
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.server.seen.append((self.path, self.headers.get('Authorization'), body))
        ids = [p['packet_id'] for p in body['packets']]
        self.server.committed.update(ids)
        mode = self.server.mode
        if mode == 'timeout': time.sleep(3.5)
        ack = {'schema':'network.packets.ack.v1', 'site_id':body['site_id'], 'packet_ids':ids}
        status = 200
        if mode == 'partial': ack['packet_ids'] = ids[:-1]
        if mode == 'duplicate': ack['packet_ids'] = [ids[0]] * len(ids)
        if mode == 'wrong_site': ack['site_id'] = 'wrong'
        if mode == 'wrong_schema': ack['schema'] = 'wrong'
        if mode == 'redirect': status = 302
        data = json.dumps(ack).encode()
        self.send_response(status); self.send_header('Content-Length', str(len(data))); self.end_headers()
        try: self.wfile.write(data)
        except OSError: pass

class UploadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='E2047-')
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)/'capture.sqlite3'
        self.store = PacketStore(self.path)
        self.server = ThreadingHTTPServer(('127.0.0.1',0),MockIngest)
        self.server.seen=[]; self.server.committed=set(); self.server.mode='ok'
        self.server_thread=threading.Thread(target=self.server.serve_forever,daemon=True); self.server_thread.start()
        self.env={'NETWORK_UPLOAD_URL':'http://127.0.0.1:%d/api/v1/network/ingest/batches'%self.server.server_port,
                  'NETWORK_UPLOAD_TOKEN':'test-token', 'NETWORK_UPLOAD_SITE_ID':'site-local'}
        self.addCleanup(self.cleanup_server)
    def cleanup_server(self):
        self.server.shutdown(); self.server.server_close(); self.server_thread.join(3)
    def tearDown(self):
        self.store.close()
    def uploader(self): return PacketUploader(self.store, self.env, autostart=False)

    def test_config_secure_default(self):
        self.assertFalse(_configuration({})[0])
        for url in ('http://example.com/api/v1/network/ingest/batches',
                    'http://127.0.0.1@evil.example/api/v1/network/ingest/batches',
                    'http://127.0.0.1/api/v1/network/ingest/batches?token=x'):
            self.assertIsNone(_configuration(dict(self.env, NETWORK_UPLOAD_URL=url))[0])
        self.assertTrue(_configuration(dict(self.env, NETWORK_UPLOAD_URL='https://example.com/api/v1/network/ingest/batches'))[0])
        self.assertFalse(_configuration(dict(self.env, NETWORK_UPLOAD_TOKEN='a\nb'))[0])

    def test_partial_retries_restart_and_idempotent(self):
        add(self.store,1); add(self.store,2)
        u=self.uploader(); self.server.mode='partial'
        self.assertEqual(u.run_once(),'failed')
        self.assertEqual(u.status()['failed'],2)
        self.assertEqual(u.status()['uploaded'],0)
        original=self.server.seen[0][2]
        self.assertEqual(original['schema'],'network.packets.v1')
        self.assertEqual(self.server.seen[0][:2],('/api/v1/network/ingest/batches','Bearer test-token'))
        self.assertEqual(u.run_once(),'idle')
        self.store.close(); self.store=PacketStore(self.path,require_existing=True)
        u=self.uploader(); self.assertEqual(u.status()['failed'],2)
        self.server.mode='ok'; self.assertEqual(u.retry(),(True,2))
        self.assertEqual(u.run_once(),'uploaded')
        self.assertEqual(u.status()['uploaded'],2)
        self.assertEqual(len(self.server.committed),2)
        self.assertEqual(self.server.seen[1][2],original)
        self.assertEqual(u.run_once(),'idle')
        self.assertNotIn('test-token',json.dumps(u.status()))

    def test_ack_validation_and_100_limit(self):
        for i in range(1,102): add(self.store,i)
        u=self.uploader()
        for mode in ('duplicate','wrong_site','wrong_schema','redirect'):
            self.server.mode=mode
            self.assertEqual(u.run_once(),'failed'); self.assertEqual(u.status()['uploaded'],0)
            u.retry()
        self.server.mode='ok'
        self.assertEqual(u.run_once(),'uploaded'); self.assertEqual(len(self.server.seen[-1][2]['packets']),100)
        self.assertEqual(u.run_once(),'uploaded'); self.assertEqual(len(self.server.seen[-1][2]['packets']),1)
        self.assertEqual(u.status()['uploaded'],101)

    def test_offline_backoff_and_no_pending_prune(self):
        add(self.store,1); add(self.store,2); self.store.max_rows=1
        self.assertEqual(self.store.prune(),0)
        probe=socket.socket(); probe.bind(('127.0.0.1',0)); port=probe.getsockname()[1]; probe.close()
        env=dict(self.env, NETWORK_UPLOAD_URL='http://127.0.0.1:%d/api/v1/network/ingest/batches'%port)
        u=PacketUploader(self.store,env,autostart=False)
        self.assertEqual(u.run_once(),'failed'); self.assertEqual(u.status()['failed'],2)
        with self.store.lock: first=self.store.db.execute('select attempts,next_try_at from upload_outbox limit 1').fetchone()
        self.assertEqual(first[0],1); self.assertGreater(first[1],int(time.time()*1000)+3000)
        u.retry(); self.assertEqual(u.run_once(),'failed')
        with self.store.lock: second=self.store.db.execute('select attempts,next_try_at from upload_outbox limit 1').fetchone()
        self.assertEqual(second[0],2); self.assertGreater(second[1],int(time.time()*1000)+8000)

    def test_request_timeout_preserves_outbox(self):
        add(self.store,1); self.server.mode='timeout'; u=self.uploader()
        start=time.monotonic()
        self.assertEqual(u.run_once(),'failed')
        self.assertLess(time.monotonic()-start,5)
        self.assertEqual(u.status()['uploaded'],0)
        self.assertEqual(u.status()['failed'],1)

    def test_cli_once_missing_and_existing(self):
        add(self.store,1)
        env=dict(os.environ,**self.env)
        missing=Path(self.tmp.name)/'missing.sqlite3'
        cmd=[sys.executable,'-m','tools.mobile_gateway.upload','--db',str(missing),'--once']
        p=subprocess.run(cmd,env=env,capture_output=True,text=True,timeout=10)
        self.assertNotEqual(p.returncode,0); self.assertFalse(missing.exists())
        # Emulate a separate checkout containing only the documented modules.
        isolated=Path(self.tmp.name)/'isolated'; package=isolated/'tools'/'mobile_gateway'
        package.mkdir(parents=True)
        root=Path(__file__).resolve().parents[2]
        for name in ('__init__.py','packets.py','upload.py'):
            shutil.copyfile(root/'tools'/'mobile_gateway'/name, package/name)
        env['PYTHONPATH']=str(isolated)
        cmd[-2]=str(self.path)
        p=subprocess.run(cmd,env=env,cwd=isolated,capture_output=True,text=True,timeout=10)
        self.assertEqual(p.returncode,0,p.stderr); self.assertEqual(json.loads(p.stdout)['result'],'uploaded')
        self.assertEqual(self.store.upload_status()['uploaded'],1)

    def test_studio_worker_status_retry_and_stop(self):
        run=Path(self.tmp.name)/'studio'; run.mkdir()
        self.server.mode='partial'
        with patch.dict(os.environ,self.env,clear=True):
            state=Studio(run,8791,packets_db=self.path)
        local=Gateway(('127.0.0.1',0),state,run); local.RequestHandlerClass=StudioHandler
        thread=threading.Thread(target=local.serve_forever,daemon=True); thread.start()
        def req(method,path,origin=None):
            conn=HTTPConnection('127.0.0.1',local.server_port,timeout=3)
            headers={'Origin':origin} if origin else {}
            try:
                conn.request(method,path,headers=headers); res=conn.getresponse(); return res.status,json.loads(res.read())
            finally: conn.close()
        try:
            add(state.packets,3)
            deadline=time.monotonic()+5
            while state.uploader.status()['failed'] != 1 and time.monotonic()<deadline: time.sleep(.02)
            self.assertEqual(req('GET','/api/v1/upload/status')[1]['failed'],1)
            self.assertEqual(req('POST','/api/v1/upload/retry','http://evil.example')[0],403)
            self.server.mode='ok'
            self.assertEqual(req('POST','/api/v1/upload/retry','http://127.0.0.1:%d'%local.server_port)[0],200)
            deadline=time.monotonic()+5
            while state.uploader.status()['uploaded'] != 1 and time.monotonic()<deadline: time.sleep(.02)
            self.assertEqual(state.uploader.status()['uploaded'],1)
        finally:
            local.shutdown(); local.server_close(); thread.join(3); state.close()
            self.assertFalse(state.uploader.worker.is_alive())

if __name__=='__main__': unittest.main()
