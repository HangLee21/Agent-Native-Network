"""Isolated HTTP demo contract checks; no devices or external network."""
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
import stat
from types import SimpleNamespace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from tools.mobile_gateway.upload import _configuration
from tools.mobile_gateway.topology_upload import TopologyUploader
from remote_worker import Cloud, CloudError, Worker, demo_identity
from remote_execution import Adapters
from test_remote_control import COMMAND, FakeTailnet, FakeMonitor
from test_integration import MockCloud


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_): pass
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.server.requests.append((self.path, body, self.headers.get('Authorization')))
        if '/poll?' in self.path and getattr(self.server, 'fixed_gateway', None):
            if self.path.split('/gateways/',1)[1].split('/',1)[0] != self.server.fixed_gateway:
                self.send_response(403);self.end_headers();return
        if '/poll?' in self.path:
            c = dict(COMMAND, gateway_id=self.server.gateway, claim_id='a'*64)
            result = {'command': c if len(self.server.requests) == 1 else None}
        else:
            result = {'request_id': COMMAND['request_id'], 'state': body['state']}
        raw = json.dumps(result).encode()
        self.send_response(200); self.send_header('Content-Length', str(len(raw)))
        self.end_headers(); self.wfile.write(raw)

class Source(BaseHTTPRequestHandler):
    def log_message(self, *_): pass
    def do_GET(self):
        raw=json.dumps({'schema':'lora.topology.v1','source':'gateway_udp_lrn1',
                        'receiver':{'gateway_observed':True},'reports':[]}).encode()
        self.send_response(200);self.send_header('Content-Length',str(len(raw)))
        self.end_headers();self.wfile.write(raw)


class DemoTests(unittest.TestCase):
    def test_config_explicit_and_production(self):
        env = {'NETWORK_SERVER_URL':'http://example.invalid', 'NETWORK_SITE_ID':'lab_01'}
        self.assertIsNone(_configuration(env)[0])
        self.assertIsNotNone(_configuration(env, allow_demo_http=True)[0])
        with self.assertRaises(ValueError): Cloud(env['NETWORK_SERVER_URL'], 'x'*32)
        self.assertEqual(Cloud(env['NETWORK_SERVER_URL'], '', True).scheme, 'http')
        env['NETWORK_SERVER_URL'] = 'https://example.invalid'
        self.assertIsNotNone(_configuration(env)[0])
        self.assertEqual(Cloud(env['NETWORK_SERVER_URL'], 'x'*32).scheme, 'https')

    def test_identity_persistent_and_rejects_bad_site(self):
        with tempfile.TemporaryDirectory() as td:
            original = Path.lstat
            def private_stat(path):
                x=original(path)
                return SimpleNamespace(st_mode=stat.S_IFREG|0o600, st_uid=x.st_uid) if os.name == 'nt' else x
            with patch.object(os, 'getuid', return_value=Path(td).stat().st_uid, create=True), patch.object(Path, 'lstat', private_stat):
                a = demo_identity({'site_id':'lab_01'}, Path(td))
                self.assertEqual(a, demo_identity({'site_id':'lab_01'}, Path(td)))
                with self.assertRaises(ValueError): demo_identity({'site_id':'../bad'}, Path(td))

    def test_explicit_gateway_and_state_binding(self):
        with tempfile.TemporaryDirectory() as td:
            original = Path.lstat
            def private_stat(path):
                x=original(path)
                return SimpleNamespace(st_mode=stat.S_IFREG|0o600, st_uid=x.st_uid) if os.name == 'nt' else x
            config={'site_id':'lab_01','gateway_id':'demo_gateway'}
            with patch.object(os, 'getuid', return_value=Path(td).stat().st_uid, create=True), patch.object(Path, 'lstat', private_stat):
                a=demo_identity(config,Path(td))
                self.assertEqual(a['gateway_id'],'demo_gateway')
                self.assertEqual(a,demo_identity(config,Path(td)))
                with self.assertRaises(ValueError):demo_identity({'site_id':'lab_01','gateway_id':'other'},Path(td))
                with self.assertRaises(ValueError):demo_identity({'site_id':'other','gateway_id':'demo_gateway'},Path(td))
                with self.assertRaises(ValueError):demo_identity({'site_id':'lab_01','gateway_id':'bad/id'},Path(td))
                (Path(td)/'demo-identity.json').unlink()
                (Path(td)/'remote-claims.sqlite').touch()
                with self.assertRaises(ValueError):demo_identity(config,Path(td))

    def test_missing_retained_gateway_fails_without_replacing_it(self):
        with tempfile.TemporaryDirectory() as td:
            state=Path(td)
            (state/'demo-identity.json').write_text('{"site_id":"lab_01","gateway_id":"demo_gateway"}')
            with self.assertRaises(ValueError):demo_identity({'site_id':'lab_01','gateway_id':'demo_gateway'},state)
            self.assertFalse((state/'demo-gateway-id').exists())

    def test_fixed_gateway_http_contract(self):
        cloud=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        cloud.requests=[];cloud.gateway='demo_gateway';cloud.fixed_gateway='demo_gateway'
        thread=threading.Thread(target=cloud.serve_forever,daemon=True);thread.start()
        try:
            client=Cloud('http://127.0.0.1:%d'%cloud.server_port,'',True)
            with self.assertRaises(CloudError) as error:
                client.post('/gateways/wrong/poll?wait_ms=0',{'site_id':'lab_01','capabilities':[]})
            self.assertEqual(error.exception.status,403)
            self.assertIn('command',client.post('/gateways/demo_gateway/poll?wait_ms=0',{'site_id':'lab_01','capabilities':[]}))
        finally:cloud.shutdown();cloud.server_close();thread.join(5)

    def test_topology_session_and_snapshot_http(self):
        cloud=ThreadingHTTPServer(('127.0.0.1',0),MockCloud)
        cloud.offline=False;cloud.registration=None;cloud.uploads=[]
        source=ThreadingHTTPServer(('127.0.0.1',0),Source)
        for server in (cloud,source):threading.Thread(target=server.serve_forever,daemon=True).start()
        try:
            with tempfile.TemporaryDirectory() as td:
                env={'NETWORK_SERVER_URL':'http://127.0.0.1:%d'%cloud.server_port,'NETWORK_SITE_ID':'lab_01'}
                config,err=_configuration(env,allow_demo_http=True)
                self.assertIsNone(err)
                u=TopologyUploader(Path(td)/'state.sqlite','http://127.0.0.1:%d/api/v1/lora/topology'%source.server_port,config)
                try:
                    ack=u.run_once();self.assertEqual(ack['snapshot_seq'],1)
                    self.assertEqual(cloud.uploads[0]['site_id'],'lab_01')
                finally:u.close()
        finally:
            for server in (source,cloud):server.shutdown();server.server_close()

    def test_real_http_worker_and_matched_receipt(self):
        cloud = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        cloud.requests=[];cloud.gateway='gw_mock'
        thread=threading.Thread(target=cloud.serve_forever, daemon=True);thread.start()
        try:
            with tempfile.TemporaryDirectory() as td:
                identity={'site_id':'lab_01','gateway_id':cloud.gateway,'gateway_token':''}
                adapter=Adapters({'tailscale':{'mapping':'fake','manual_contract_verified':True}}, tailnet_factory=FakeTailnet)
                w=Worker(Path(td),identity,['tailscale'],Cloud('http://127.0.0.1:%d'%cloud.server_port,'',True),adapter,FakeMonitor())
                try:
                    w.step();w.step();w.step()
                    w.db.execute("UPDATE work SET due=0 WHERE stage='observe'")
                    w.step();w.step()
                    reports=[body for path,body,auth in cloud.requests if '/result' in path]
                    self.assertEqual([x['state'] for x in reports],['submitted','received'])
                    self.assertEqual(reports[0]['source']['seq'],8)
                    self.assertEqual(reports[1]['receipt']['seq'],8)
                    self.assertEqual(reports[1]['receipt']['observer'],COMMAND['dst'])
                    self.assertTrue(all(auth is None for _,_,auth in cloud.requests))
                finally:w.close()
        finally:
            cloud.shutdown();cloud.server_close();thread.join(5)


if __name__ == '__main__': unittest.main()
