"""D-046: loopback HTTP error propagation, no hardware or formal service."""
import json
import socket
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from tools.mobile_gateway.inject import SerialInjector, InjectError
from tools.mobile_gateway.server import Gateway
from tools.mobile_gateway.studio import Studio, StudioHandler
from tools.mid_baseline.gateway_probe.topology_server import handler_for

A='02:00:00:00:00:01'
B='02:00:00:00:00:02'


class ReplyHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers['Content-Length']))
        self.server.calls += 1
        self.send_response(self.server.status)
        self.send_header('Content-Type','application/json; charset=utf-8')
        self.send_header('Content-Length',str(len(self.server.payload)))
        self.end_headers()
        self.wfile.write(self.server.payload)
    def log_message(self,*args):
        pass


class GatewayErrors(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='d046-http-')
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.gateway=ThreadingHTTPServer(('127.0.0.1',0),ReplyHandler)
        self.gateway.calls=0
        self.gateway.status=400
        self.gateway.payload=b'{}'
        self.gateway_thread=threading.Thread(target=self.gateway.serve_forever,daemon=True)
        self.gateway_thread.start()
        self.addCleanup(self.close_gateway)
        self.config=self.root/'inject.json'
        self.config.write_text(json.dumps({'schema':'network.inject.v2','transport':'lora',
                               'lora_base':f'http://127.0.0.1:{self.gateway.server_port}'}),encoding='utf-8')
        self.injector=SerialInjector(self.config)

    def close_gateway(self):
        self.gateway.shutdown()
        self.gateway.server_close()
        self.gateway_thread.join(5)
        self.assertFalse(self.gateway_thread.is_alive())

    def set_response(self,status,value):
        self.gateway.status=status
        self.gateway.payload=json.dumps(value,ensure_ascii=False).encode('utf-8')

    def test_rejection_survives_studio_http_endpoint(self):
        reason='网关没有可用的下行会话'
        self.set_response(400,{'ok':False,'error':reason})
        (self.root/'run').mkdir()
        self.state=Studio(self.root/'run',8791,packets_db=self.root/'packets.sqlite3',injector=self.injector)
        self.studio=Gateway(('127.0.0.1',0),self.state,self.root)
        self.studio.RequestHandlerClass=StudioHandler
        thread=threading.Thread(target=self.studio.serve_forever,daemon=True)
        thread.start()
        try:
            port=self.studio.server_address[1]
            conn=HTTPConnection('127.0.0.1',port,timeout=5)
            body=json.dumps({'origin':A,'dst':B,'payload_hex':'aa','request_id':'request-1234'})
            conn.request('POST','/api/v1/inject',body,{'Origin':f'http://127.0.0.1:{port}',
                         'Host':f'127.0.0.1:{port}','Content-Type':'application/json'})
            resp=conn.getresponse(); value=json.loads(resp.read());conn.close()
            self.assertEqual(resp.status,503)
            self.assertEqual(value['code'],'INJECT_DEVICE_ERROR')
            self.assertIn(reason,value['error'])
            self.assertNotIn('unavailable',value['error'])
            self.assertEqual(self.injector.status()['last_error'],reason)
            self.assertIsNone(self.injector.status()['last'])
            self.assertEqual(self.gateway.calls,1)
        finally:
            self.studio.shutdown();self.studio.server_close();thread.join(5);self.state.close()
            self.assertFalse(thread.is_alive())

    def test_non_json_and_unexpected_json_http_errors(self):
        for payload in (b'<html>bad</html>', b'{"error": 4}', b'\xff', b'x'*65537):
            with self.subTest(payload=payload[:16]):
                self.gateway.payload=payload
                with self.assertRaises(InjectError) as error:
                    self.injector.send(A,B,'aa','request-1234')
                self.assertIn('HTTP 400 without a valid gateway error',str(error.exception))
                self.assertNotIn('unavailable',str(error.exception))
        self.assertEqual(self.gateway.calls,4)

    def test_transport_failure_stays_unavailable(self):
        sock=socket.socket();sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        self.addCleanup(sock.close)  # bound but not listening: reliably refuses loopback
        self.config.write_text(json.dumps({'schema':'network.inject.v2','transport':'lora',
                               'lora_base':f'http://127.0.0.1:{port}'}),encoding='utf-8')
        with self.assertRaises(InjectError) as error:
            self.injector.send(A,B,'aa','request-1234')
        self.assertIn('LoRa gateway unavailable:',str(error.exception))
        self.assertEqual(self.gateway.calls,0)

    def test_real_gateway_handler_returns_missing_anchor(self):
        class EmptyTopology:
            lock=threading.Lock()
            reports={}
        server=ThreadingHTTPServer(('127.0.0.1',0),handler_for(EmptyTopology()))
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            self.config.write_text(json.dumps({'schema':'network.inject.v2','transport':'lora',
                                   'lora_base':f'http://127.0.0.1:{server.server_port}'}),encoding='utf-8')
            with self.assertRaises(InjectError) as error:
                self.injector.send(A,B,'aa','request-1234')
            self.assertIn('target has no recent LRN1 report',str(error.exception))
            self.assertNotIn('unavailable',str(error.exception))
        finally:
            server.shutdown();server.server_close();thread.join(5)
            self.assertFalse(thread.is_alive())

    def test_success_preserves_states_and_no_automatic_retry(self):
        for state in ('sent','accepted','executed'):
            self.set_response(200,{'ok':True,'command':{'state':state,'cmd_id':'123','packet_seq':2,'target_boot':3}})
            result=self.injector.send(A,B,'aa','request-1234')
            self.assertEqual(result['delivery_status'],'lora_'+state)
            self.assertTrue(result['accepted'])
            self.assertEqual(result['transport'],'lora')
            self.assertIsNone(self.injector.status()['last_error'])
        self.assertEqual(self.gateway.calls,3)

    def test_200_rejection_remains_rejected(self):
        self.set_response(200,{'ok':False,'error':'no anchor'})
        with self.assertRaises(InjectError) as error:
            self.injector.send(A,B,'aa','request-1234')
        self.assertIn('no anchor',str(error.exception))
        self.assertEqual(self.gateway.calls,1)

    def test_server_error_keeps_reason_without_claiming_rejection(self):
        self.set_response(503,{'ok':False,'error':'receiver restarting'})
        with self.assertRaises(InjectError) as error:
            self.injector.send(A,B,'aa','request-1234')
        self.assertIn('HTTP 503: receiver restarting',str(error.exception))
        self.assertNotIn('rejected the command',str(error.exception))
        self.assertEqual(self.gateway.calls,1)


if __name__=='__main__':
    unittest.main()
