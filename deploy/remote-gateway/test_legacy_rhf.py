"""Reproducible loopback test without hardware or external network."""
import hashlib
import base64
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE=Path(__file__).resolve().parent
PI=HERE.parent/'pi-gateway'


def wait_for(test):
    deadline=time.monotonic()+12
    while time.monotonic()<deadline:
        if test():return
        time.sleep(.05)
    raise AssertionError('timed out')


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def respond(self,data,code=200):
        data=json.dumps(data).encode()
        self.send_response(code);self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
    def do_GET(self):
        self.respond({'schema':'lora.topology.v1','source':'gateway_udp_lrn1',
                      'receiver':{'state':'receiving','gateway_observed':self.server.source_ready},'reports':[]})
    def do_POST(self):
        body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.server.offline:return self.respond({},503)
        if self.path.endswith('/session'):
            if self.server.session is None:self.server.session=body
            if body!=self.server.session:return self.respond({},409)
            return self.respond(dict(schema='network.topology.session.ack.v1',site_id=body['site_id'],
                    publisher_id=body['publisher_id'],registration_id=body['registration_id'],publisher_epoch=1))
        assert hashlib.sha256(body['topology_json'].encode()).hexdigest()==body['snapshot_sha256']
        self.server.uploads.append(body)
        reply={k:body[k] for k in ('site_id','publisher_id','publisher_epoch','snapshot_seq','snapshot_sha256')}
        reply.update(schema='network.topology.ack.v1',server_received_at_ms=123)
        self.respond(reply)


class LegacyRHFTests(unittest.TestCase):
    def test_legacy_semtech_udp_v2_through_pi_to_mock_cloud(self):
        with tempfile.TemporaryDirectory() as td:
            target=Path(td)/'pi'
            subprocess.run([sys.executable,str(PI/'install.py'),'--target',str(target)],check=True,capture_output=True)
            def port(kind):
                with socket.socket(socket.AF_INET,kind) as s:
                    s.bind(('127.0.0.1',0));return s.getsockname()[1]
            udp,http=port(socket.SOCK_DGRAM),port(socket.SOCK_STREAM)
            cloud=ThreadingHTTPServer(('127.0.0.1',0),Handler)
            cloud.offline=False;cloud.source_ready=True;cloud.session=None;cloud.uploads=[]
            th=threading.Thread(target=cloud.serve_forever,daemon=True);th.start()
            c={'udp_port':udp,'http_port':http,'interval_s':2,'server_url':'http://127.0.0.1:%d'%cloud.server_port,
               'site_id':'lab_01','state_dir':str(target/'state')}
            (target/'settings.json').write_text(json.dumps(c),encoding='utf-8')
            env=os.environ.copy()
            for key in ('NETWORK_TOKEN','NETWORK_UPLOAD_TOKEN','NETWORK_SERVER_URL','NETWORK_SITE_ID','NETWORK_UPLOAD_URL','NETWORK_UPLOAD_SITE_ID'):
                env.pop(key,None)
            env.update(NETWORK_SERVER_URL=c['server_url'],NETWORK_SITE_ID='lab_01',PYTHONPATH=str(target))
            source='http://127.0.0.1:%d/api/v1/lora/topology'%http
            if os.name=='posix':
                receiver=[sys.executable,'-B',str(target/'run.py'),'receiver','--config',str(target/'settings.json')]
                uploader=[sys.executable,'-B',str(target/'run.py'),'uploader','--config',str(target/'settings.json')]
            else:
                receiver=[sys.executable,'-B',str(target/'receive_only.py'),'--udp-port',str(udp),'--http-port',str(http)]
                uploader=[sys.executable,'-B','-m','tools.mobile_gateway.topology_upload','--state',str(target/'state/topology-publisher.sqlite'),'--source',source,'--interval','2']
            processes=[]
            def start(cmd):
                p=subprocess.Popen(cmd,cwd=target,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                processes.append(p);return p
            try:
                start(receiver)
                opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
                def ready():
                    try:return json.load(opener.open(source,timeout=1))['receiver']['worker_state']=='running'
                    except OSError:return False
                wait_for(ready)
                payload=bytearray(48);payload[:8]=b'LRN1'+bytes([44,20,0,0])
                payload[8:14]=bytes.fromhex('020000000002')
                struct.pack_into('<IIQ',payload,14,17,1,100);payload[35]=2
                struct.pack_into('<I',payload,36,10000)
                struct.pack_into('<I',payload,44,zlib.crc32(payload[:44]))
                eui=bytes.fromhex('0102030405060708')
                with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as s:
                    s.settimeout(2)
                    s.sendto(b'\x02\x11\x22\x02'+eui,('127.0.0.1',udp))
                    self.assertEqual(s.recv(64),b'\x02\x11\x22\x04')
                    body=json.dumps({'rxpk':[{'data':base64.b64encode(payload).decode()}]}).encode()
                    s.sendto(b'\x02\x33\x44\x00'+eui+body,('127.0.0.1',udp))
                    self.assertEqual(s.recv(64),b'\x02\x33\x44\x01')
                start(uploader);wait_for(lambda:len(cloud.uploads)>0)
                report=json.loads(cloud.uploads[-1]['topology_json'])['reports'][0]['report']
                self.assertEqual(report['observer_id'],'02:00:00:00:00:02')
                self.assertEqual(cloud.uploads[-1]['site_id'],'lab_01')
            finally:
                for p in processes:
                    if p.poll() is None:p.terminate()
                    p.wait(timeout=5)
                cloud.shutdown();cloud.server_close();th.join(5)


if __name__=='__main__':unittest.main()
