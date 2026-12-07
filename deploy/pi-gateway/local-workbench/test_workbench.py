"""Loopback-only installation and integration smoke; no device commands."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlencode
from tools.mobile_gateway.inject import SerialInjector, InjectError
from tools.mobile_gateway.control_guard import ControlGuard, ControlBusy

HERE=Path(__file__).resolve().parent

def port():
    with socket.socket() as s:
        s.bind(('127.0.0.1',0));return s.getsockname()[1]

class WorkbenchTests(unittest.TestCase):
    def test_bridge_refuses_reconnection_after_verified_service_disappears(self):
        replacement=[]
        class OldService(BaseHTTPRequestHandler):
            requests=0
            def log_message(self,*args):pass
            def do_GET(self):
                type(self).requests+=1;self.send_response(200);self.send_header('Content-Length','2');self.end_headers();self.wfile.write(b'{}')
            def do_POST(self):
                type(self).requests+=1;self.send_response(200);self.send_header('Content-Length','2');self.end_headers();self.wfile.write(b'{}')
        class Replaced(BaseHTTPRequestHandler):
            protocol_version='HTTP/1.1'
            def log_message(self,*args):pass
            def do_GET(self):
                if self.path=='/__local_workbench_ready':
                    address=self.server.server_address
                    self.server.shutdown();self.server.server_close()
                    replacement.append(ThreadingHTTPServer(address,OldService))
                    threading.Thread(target=replacement[0].serve_forever,daemon=True).start()
                    data=json.dumps({'nonce':'test-nonce','pid':os.getpid(),'role':'studio'}).encode()
                    self.send_response(200);self.send_header('Content-Length',str(len(data)))
                    self.send_header('Connection','close');self.end_headers();self.wfile.write(data)
                    self.close_connection=True
                else:
                    self.send_error(404)
        server=ThreadingHTTPServer(('127.0.0.1',0),Replaced)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        module=(HERE/'scripts/network-studio/engineering-relay.mjs').as_uri()
        js='import {createServer} from "node:http"; import {engineeringHandler} from '+json.dumps(module)+'; let s=createServer(engineeringHandler); s.listen(0,"127.0.0.1",()=>console.log(s.address().port));'
        env=os.environ.copy();env.update(LOCAL_WORKBENCH_NONCE='test-nonce',LOCAL_WORKBENCH_STUDIO_PORT=str(server.server_port),LOCAL_WORKBENCH_STUDIO_PID=str(os.getpid()))
        bridge=subprocess.Popen(['node','--input-type=module','-e',js],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,env=env)
        try:
            bridge_port=int(bridge.stdout.readline().strip())
            query=urlencode({'base':'http://127.0.0.1:%d'%server.server_port,'resource':'/api/v1/inject'})
            body=json.dumps({'origin':'02:00:00:00:00:01','dst':'02:00:00:00:00:02','payload_hex':'61','request_id':'probe_0001'}).encode()
            request=urllib.request.Request('http://127.0.0.1:%d/__baseline_engineering?'%bridge_port+query,data=body,
                headers={'X-Baseline-Engineering':'operator','Origin':'http://127.0.0.1:%d'%bridge_port,'Content-Type':'application/json'})
            with self.assertRaises(urllib.error.HTTPError) as result:
                urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request,timeout=4)
            self.assertEqual(result.exception.code,502)
            self.assertEqual(len(replacement),1)
            self.assertEqual(OldService.requests,0)
        finally:
            bridge.terminate();bridge.wait(timeout=5)
            bridge.stdout.close();bridge.stderr.close()
            server.shutdown();server.server_close();thread.join()
            if replacement:replacement[0].shutdown();replacement[0].server_close()

    def test_occupied_studio_or_demo_never_opens_ui_or_writes_old_service(self):
        for occupied in ('studio_port','demo_port'):
            with self.subTest(occupied=occupied), tempfile.TemporaryDirectory() as temp:
                class Old(BaseHTTPRequestHandler):
                    writes=0
                    def log_message(self,*args):pass
                    def do_GET(self):
                        if self.path=='/api/v1/demo/dual-once/bridge-probe-0001':
                            status=404;value={'request_id':'bridge-probe-0001','state':'not_found','flows':[]}
                        else:
                            status=200;value={'status':'ok','role':'observation_only','gateway_instance':'old'}
                        body=json.dumps(value).encode()
                        self.send_response(status);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
                    def do_POST(self):
                        type(self).writes+=1;self.send_response(200);self.send_header('Content-Length','2');self.end_headers();self.wfile.write(b'{}')
                old=ThreadingHTTPServer(('127.0.0.1',0),Old)
                thread=threading.Thread(target=old.serve_forever,daemon=True);thread.start()
                root=Path(temp)/'installed'
                subprocess.run([sys.executable,'-B',str(HERE/'install.py'),'--target',str(root)],check=True,stdout=subprocess.PIPE)
                values=[]
                while len(values)<4:
                    value=port()
                    if value not in values and value!=old.server_port:values.append(value)
                settings=dict(zip(('ui_port','studio_port','demo_port','topology_port'),values));settings[occupied]=old.server_port
                (root/'state/settings.json').write_text(json.dumps(settings),encoding='utf-8')
                p=subprocess.Popen([sys.executable,'-B',str(root/'run.py')],cwd=str(root),stdout=subprocess.PIPE,stderr=subprocess.PIPE)
                try:
                    deadline=time.monotonic()+15
                    while p.poll() is None and time.monotonic()<deadline:
                        resource='/api/v1/inject' if occupied=='studio_port' else '/api/v1/demo/dual-once'
                        query=urlencode({'base':'http://127.0.0.1:%d'%old.server_port,'resource':resource})
                        value={'origin':'02:00:00:00:00:01','dst':'02:00:00:00:00:02','payload_hex':'61','request_id':'probe_0001'}
                        if occupied=='demo_port':
                            value={'request_id':'probe_0001','flows':[{'src':'02:00:00:00:00:01','dst':'02:00:00:00:00:02','payload_hex':'61'},
                                                                        {'src':'02:00:00:00:00:03','dst':'02:00:00:00:00:04','payload_hex':'62'}]}
                        payload=json.dumps(value).encode()
                        req=urllib.request.Request('http://127.0.0.1:%d/__baseline_engineering?'%settings['ui_port']+query,
                            data=payload,headers={'X-Baseline-Engineering':'operator','Origin':'http://127.0.0.1:%d'%settings['ui_port'],'Content-Type':'application/json'})
                        try:urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req,timeout=.2)
                        except OSError:pass
                        time.sleep(.02)
                    self.assertIsNotNone(p.poll(),'startup failed to stop')
                    self.assertNotEqual(p.returncode,0)
                    self.assertEqual(Old.writes,0)
                    self.assertTrue(thread.is_alive())
                    with socket.socket() as check:self.assertNotEqual(check.connect_ex(('127.0.0.1',settings['ui_port'])),0)
                finally:
                    if p.poll() is None:p.terminate();p.wait(timeout=12)
                    if p.stdout:p.stdout.close()
                    if p.stderr:p.stderr.close()
                    old.shutdown();old.server_close();thread.join()

    def test_mobility_and_demo_share_control_guard(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);injector=SerialInjector(root/'inject.json')
            injector.reserve_mobility('run_0001')
            self.assertTrue((root/'control-guard.pending').exists())
            with self.assertRaises(ControlBusy):ControlGuard(root).acquire()
            injector.release_mobility('run_0001')
            guard=ControlGuard(root);guard.acquire()
            with self.assertRaises(InjectError):injector.reserve_mobility('run_0002')
            guard.release()

    def test_install_and_loopback_services(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)/'installed'
            subprocess.run([sys.executable,'-B',str(HERE/'install.py'),'--target',str(root)],check=True,stdout=subprocess.PIPE)
            values=[]
            while len(values)<4:
                value=port()
                if value not in values:values.append(value)
            settings=dict(zip(('ui_port','studio_port','demo_port','topology_port'),values))
            (root/'state/settings.json').write_text(json.dumps(settings),encoding='utf-8')
            # Both inherited variables and a local .env are deliberately populated; no uploader may start.
            (root/'.env').write_text('NETWORK_SERVER_URL=http://127.0.0.1:12345\nNETWORK_SITE_ID=synthetic\nNETWORK_TOKEN=synthetic\n',encoding='utf-8')
            env=os.environ.copy();env.update(NETWORK_SERVER_URL='http://127.0.0.1:12345',NETWORK_SITE_ID='synthetic',NETWORK_TOKEN='synthetic')
            p=subprocess.Popen([sys.executable,'-B',str(root/'run.py')],cwd=str(root),stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=env,
                               creationflags=getattr(subprocess,'CREATE_NEW_PROCESS_GROUP',0))
            try:
                opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
                deadline=time.monotonic()+20
                while True:
                    try:
                        with opener.open('http://127.0.0.1:%d/studio.html'%settings['ui_port'],timeout=1) as response:
                            self.assertEqual(response.status,200);break
                    except OSError:
                        if p.poll() is not None: self.fail('workbench exited: '+p.stderr.read().decode(errors='replace'))
                        if time.monotonic()>deadline:self.fail('workbench startup timeout')
                        time.sleep(.1)
                with opener.open('http://127.0.0.1:%d/health'%settings['studio_port'],timeout=2) as response:
                    self.assertEqual(json.load(response)['status'],'ok')
                with opener.open('http://127.0.0.1:%d/api/v1/upload/status'%settings['studio_port'],timeout=2) as response:
                    upload=json.load(response);self.assertFalse(upload['configured']);self.assertFalse(upload['worker_running'])
                query=urlencode({'base':'http://127.0.0.1:%d'%settings['studio_port'],'resource':'/api/v1/mobility/status'})
                request=urllib.request.Request('http://127.0.0.1:%d/__baseline_engineering?'%settings['ui_port']+query,
                                               headers={'X-Baseline-Engineering':'operator'})
                with opener.open(request,timeout=3) as response:
                    self.assertEqual(json.load(response)['state'],'idle')
                query=urlencode({'base':'http://127.0.0.1:%d'%settings['demo_port'],'resource':'/api/v1/demo/dual-once/bridge-probe-0001'})
                request=urllib.request.Request('http://127.0.0.1:%d/__baseline_engineering?'%settings['ui_port']+query,
                                               headers={'X-Baseline-Engineering':'operator'})
                with self.assertRaises(urllib.error.HTTPError) as demo_response:
                    opener.open(request,timeout=3)
                self.assertEqual(demo_response.exception.code,404)
                self.assertEqual(json.load(demo_response.exception)['state'],'not_found')
                try: opener.open('http://127.0.0.1:%d/api/v1/demo/dual-once/bridge-probe-0001'%settings['demo_port'],timeout=2)
                except urllib.error.HTTPError as exc:self.assertEqual(exc.code,404)
                config=json.loads((root/'frontend/dist/network-config.json').read_text())
                self.assertEqual(config['profiles']['gateway']['apiBaseUrl'],'http://127.0.0.1:%d'%settings['studio_port'])
            finally:
                if os.name=='nt':
                    p.send_signal(__import__('signal').CTRL_BREAK_EVENT)
                else:p.terminate()
                try:p.wait(timeout=12)
                except subprocess.TimeoutExpired:p.kill();p.wait()
                if p.stdout:p.stdout.close()
                if p.stderr:p.stderr.close()
            for name in ('ui_port','studio_port','demo_port'):
                with socket.socket() as check:
                    check.settimeout(.5)
                    self.assertNotEqual(check.connect_ex(('127.0.0.1',settings[name])),0,'test process left a listener')

if __name__=='__main__':unittest.main()
