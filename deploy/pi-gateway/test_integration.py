"""Mock-only reproducible receiver and publisher integration."""
import base64
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import socket
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import topology_server as receiver

ROOT = Path(__file__).resolve().parent


def free_port(kind):
    with socket.socket(socket.AF_INET, kind) as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def wait_for(predicate, timeout=12):
    end = time.monotonic()+timeout
    while time.monotonic() < end:
        if predicate(): return
        time.sleep(.05)
    raise AssertionError('timed out')


class MockCloud(BaseHTTPRequestHandler):
    def log_message(self, *args): pass
    def do_POST(self):
        body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.server.offline:
            self.send_response(503);self.end_headers();return
        if self.path.endswith('/session'):
            if self.server.registration is None:
                self.server.registration=body
            if self.server.registration != body:
                self.send_response(409);self.end_headers();return
            result=dict(schema='network.topology.session.ack.v1', site_id=body['site_id'],
                        publisher_id=body['publisher_id'],registration_id=body['registration_id'],publisher_epoch=1)
        else:
            assert hashlib.sha256(body['topology_json'].encode()).hexdigest()==body['snapshot_sha256']
            self.server.uploads.append(body)
            result={k:body[k] for k in ('site_id','publisher_id','publisher_epoch','snapshot_seq','snapshot_sha256')}
            result.update(schema='network.topology.ack.v1',server_received_at_ms=123)
        data=json.dumps(result).encode()
        self.send_response(200);self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)


class Integration(unittest.TestCase):
    def test_install_and_mock_offline_recovery_restart(self):
        with tempfile.TemporaryDirectory() as td:
            target=Path(td)/'fresh install'
            subprocess.run([sys.executable, str(ROOT/'install.py'), '--target', str(target)],check=True,capture_output=True)
            second=subprocess.run([sys.executable,str(ROOT/'install.py'),'--target',str(target)],capture_output=True)
            self.assertNotEqual(second.returncode,0)
            self.assertTrue((target/'settings.json').exists())
            initial=json.loads((target/'settings.json').read_text(encoding='utf-8'))
            self.assertEqual(initial['site_id'],'lab_01')
            self.assertEqual(initial['server_url'],'')
            self.assertIn(json.dumps(str(target/'run.py')),(target/'systemd/pi-gateway-receiver.service').read_text())
            cloud=ThreadingHTTPServer(('127.0.0.1',0),MockCloud)
            cloud.offline=True;cloud.registration=None;cloud.uploads=[]
            thread=threading.Thread(target=cloud.serve_forever,daemon=True);thread.start()
            procs=[]
            def start(args,env=None):
                p=subprocess.Popen(args,cwd=target,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                procs.append(p);return p
            try:
                udp=free_port(socket.SOCK_DGRAM);http=free_port(socket.SOCK_STREAM)
                settings={'udp_port':udp,'http_port':http,'interval_s':2,
                          'server_url':'http://127.0.0.1:%d'%cloud.server_port,
                          'site_id':'test-site','state_dir':str(target/'state')}
                (target/'settings.json').write_text(json.dumps(settings),encoding='utf-8')
                if os.name == 'posix':
                    start([sys.executable,'-B',str(target/'run.py'),'receiver','--config',str(target/'settings.json')])
                else:
                    # POSIX exec argument semantics are not available on Windows.
                    start([sys.executable,'-B',str(target/'receive_only.py'),'--udp-port',str(udp),'--http-port',str(http)])
                url='http://127.0.0.1:%d/api/v1/lora/topology'%http
                opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
                def running():
                    try:return json.load(opener.open(url,timeout=1))['receiver']['worker_state']=='running'
                    except OSError:return False
                wait_for(running)
                data=bytearray(48);data[:8]=b'LRN1'+bytes([44,20,0,0]);data[8:14]=bytes.fromhex('020000000002')
                struct.pack_into('<IIQ',data,14,17,1,100);data[35]=2
                struct.pack_into('<I',data,36,10000);struct.pack_into('<I',data,44,receiver.crc32(data[:44]))
                payload=json.dumps({'rxpk':[{'data':base64.b64encode(data).decode()}]}).encode()
                with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
                    sock.settimeout(2);sock.sendto(b'\x02\x01\x02\x00'+bytes.fromhex('0102030405060708')+payload,('127.0.0.1',udp))
                    self.assertEqual(sock.recv(64),b'\x02\x01\x02\x01')
                env=os.environ.copy();env.update(NETWORK_SERVER_URL='http://127.0.0.1:%d'%cloud.server_port,NETWORK_SITE_ID='test-site',PYTHONPATH=str(target))
                env.pop('NETWORK_TOKEN',None);env.pop('NETWORK_UPLOAD_TOKEN',None)
                state=target/'state/topology-publisher.sqlite'
                if os.name == 'posix':
                    cmd=[sys.executable,'-B',str(target/'run.py'),'uploader','--config',str(target/'settings.json')]
                else:
                    # Windows cannot exercise the Linux fcntl launcher.
                    cmd=[sys.executable,'-B','-m','tools.mobile_gateway.topology_upload','--source',url,'--state',str(state),'--interval','2']
                up=start(cmd,env)
                wait_for(state.exists)
                if os.name == 'posix':
                    blocked=subprocess.run(cmd,cwd=target,env=env,capture_output=True,timeout=5)
                    self.assertEqual(blocked.returncode,2)
                time.sleep(.4)
                self.assertEqual(cloud.uploads,[])
                cloud.offline=False
                wait_for(lambda:len(cloud.uploads)>=1)
                up.terminate();up.wait(timeout=5)
                first=cloud.uploads[-1]
                with closing(sqlite3.connect(state)) as db:
                    publisher,epoch,seq=db.execute('select publisher,epoch,seq from topology_publisher').fetchone()
                self.assertEqual(first['publisher_id'],publisher);self.assertEqual(epoch,1)
                start(cmd,env)
                wait_for(lambda:len(cloud.uploads)>=2)
                later=cloud.uploads[-1]
                self.assertEqual(later['publisher_id'],publisher)
                self.assertGreater(later['snapshot_seq'],seq)
                self.assertEqual(json.loads(later['topology_json'])['reports'][0]['report']['observer_id'],'02:00:00:00:00:02')
            finally:
                for p in procs:
                    if p.poll() is None:p.terminate()
                    p.wait(timeout=5)
                cloud.shutdown();cloud.server_close();thread.join(5)

    def test_missing_or_unsafe_configuration_rejected_before_start(self):
        with tempfile.TemporaryDirectory() as td:
            config=Path(td)/'settings.json'
            base={'udp_port':1680,'http_port':8780,'interval_s':10,
                  'server_url':'http://example.invalid','site_id':'site','state_dir':str(Path(td)/'state')}
            config.write_text(json.dumps(base),encoding='utf-8')
            result=subprocess.run([sys.executable,str(ROOT/'run.py'),'uploader','--config',str(config)],capture_output=True)
            self.assertEqual(result.returncode,2)
            self.assertFalse((Path(td)/'state').exists())
            base['server_url']='';config.write_text(json.dumps(base),encoding='utf-8')
            result=subprocess.run([sys.executable,str(ROOT/'run.py'),'uploader','--config',str(config)],capture_output=True)
            self.assertEqual(result.returncode,2)


if __name__ == '__main__':unittest.main()
