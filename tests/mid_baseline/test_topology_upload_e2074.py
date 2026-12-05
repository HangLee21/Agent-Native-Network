import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from tools.mobile_gateway.topology_upload import TopologyUploader, clean_snapshot, local_source, request_json


def fixture():
    return {'schema': 'lora.topology.v1', 'source': 'gateway_udp_lrn1', 'source_id': 'udp:private@127.0.0.1', 'selection_epoch': 1,
            'receiver': {'gateway_id': 'aabbccdd', 'state': 'receiving', 'gateway_observed': True, 'secret': 'never-send', 'last_rx_age_ms': 100},
            'reports': [{'pc_receive_age_ms': 42, 'status_age_ms': 80, 'gps_age_ms': None, 'gps': None,
                         'report': {'frame_schema': 'LRN1', 'observer_id': '02:00:00:00:00:01', 'snapshot_at_ms': 222,
                                    'neighbors': [{'peer_id': '02:00:00:00:00:02', 'seen_age_ms': 3, 'link_source': 'wifi_host'}]},
                         'lora': {'rssi_dbm': -30}, 'status': {'pi_flags': 0, 'pi_cpu_temp_c': 0}}],
            'control': {'url': 'private'}}


class MockServer(ThreadingHTTPServer):
    def __init__(self):
        super().__init__(('127.0.0.1', 0), Handler)
        self.source = fixture()
        self.session = None
        self.epoch = 0
        self.uploads = []
        self.bad_ack = False
        self.bad_session_ack = False
        self.conflict = False


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, value, status=200):
        encoded = json.dumps(value).encode()
        self.send_response(status)
        self.send_header('Content-Length', str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def do_GET(self):
        self.reply(self.server.source)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.headers.get('Authorization') != 'Bearer test-token':
            return self.reply({}, 401)
        if self.server.conflict:
            return self.reply({}, 409)
        if self.path.endswith('/session'):
            if self.server.session != body:
                if body['expected_epoch'] != self.server.epoch:
                    return self.reply({}, 409)
                self.server.session = body
                self.server.epoch += 1
            return self.reply({'schema': 'network.topology.session.ack.v1', 'site_id': body['site_id'], 'publisher_id': body['publisher_id'], 'registration_id': 'invalid' if self.server.bad_session_ack else body['registration_id'], 'publisher_epoch': self.server.epoch})
        assert hashlib.sha256(body['topology_json'].encode('utf-8')).hexdigest() == body['snapshot_sha256']
        self.server.uploads.append(body)
        ack = {k: body[k] for k in ('site_id', 'publisher_id', 'publisher_epoch', 'snapshot_seq', 'snapshot_sha256')}
        ack.update(schema='network.topology.ack.v1', server_received_at_ms=123)
        if self.server.bad_ack:
            ack['snapshot_sha256'] = 'wrong'
        self.reply(ack)


class UploadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.server = MockServer()
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        port = self.server.server_port
        self.config = ('http', '127.0.0.1', port, 'test-token', 'test-site')
        self.source = 'http://127.0.0.1:%d/api/v1/lora/topology' % port
        self.state = Path(self.tmp.name) / 'state.sqlite'

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.tmp.cleanup()

    def uploader(self):
        return TopologyUploader(self.state, self.source, self.config)

    def test_upload_restart_and_byte_identity(self):
        u = self.uploader()
        self.assertEqual(u.run_once()['snapshot_seq'], 1)
        u.close()
        u = self.uploader()
        self.assertEqual(u.run_once()['snapshot_seq'], 2)
        u.close()
        self.assertEqual(len(self.server.uploads), 2)
        value = json.loads(self.server.uploads[0]['topology_json'])
        self.assertEqual(value['reports'][0]['pc_receive_age_ms'], 42)
        self.assertIsNone(value['reports'][0]['gps'])
        self.assertNotIn('control', value)
        self.assertNotIn('secret', value['receiver'])
        self.assertNotIn('source_id', value)
        self.assertEqual(value['reports'][0]['report']['neighbors'][0]['link_source'], 'wifi_host')

    def test_mismatch_does_not_reuse_sequence(self):
        u = self.uploader()
        self.server.bad_ack = True
        with self.assertRaises(ValueError):
            u.run_once()
        self.server.bad_ack = False
        self.assertEqual(u.run_once()['snapshot_seq'], 2)
        u.close()

    def test_unavailable_and_synthetic_not_uploaded(self):
        u = self.uploader()
        self.server.source['receiver']['gateway_observed'] = False
        with self.assertRaises(ValueError):
            u.run_once()
        self.server.source = fixture()
        self.server.source['reports'][0]['report']['synthetic'] = True
        with self.assertRaises(ValueError):
            u.run_once()
        self.assertEqual(self.server.uploads, [])
        u.close()

    def test_session_conflict_does_not_auto_take_over(self):
        self.server.conflict = True
        u = self.uploader()
        with self.assertRaises(ValueError):
            u.run_once()
        self.assertEqual(self.server.uploads, [])
        u.close()

    def test_session_ack_unknown_retry_after_restart_uses_same_registration(self):
        u = self.uploader()
        self.server.bad_session_ack = True
        with self.assertRaises(ValueError):
            u.run_once()
        original = self.server.session.copy()
        u.close()
        self.server.bad_session_ack = False
        u = self.uploader()
        try:
            self.assertEqual(u.run_once()['snapshot_seq'], 1)
            self.assertEqual(self.server.session, original)
        finally:
            u.close()

    def test_source_failure_then_recovery_does_not_replay(self):
        u = self.uploader()
        try:
            self.assertEqual(u.run_once()['snapshot_seq'], 1)
            self.server.source['receiver']['gateway_observed'] = False
            with self.assertRaises(ValueError):
                u.run_once()
            self.server.source = fixture()
            self.assertEqual(u.run_once()['snapshot_seq'], 2)
            self.assertEqual(len(self.server.uploads), 2)
        finally:
            u.close()

    def test_clock_regression_explicit_new_session_and_unknown_ack(self):
        u = self.uploader()
        try:
            with patch('tools.mobile_gateway.topology_upload.time.time', return_value=2000):
                self.assertEqual(u.run_once()['snapshot_seq'], 1)
            with patch('tools.mobile_gateway.topology_upload.time.time', return_value=1000):
                with self.assertRaisesRegex(ValueError, 'capture clock regressed'):
                    u.run_once()
            self.assertEqual(len(self.server.uploads), 1)
            u.prepare_new_session()
            self.server.bad_session_ack = True
            with self.assertRaisesRegex(ValueError, 'session acknowledgement mismatch'):
                u.run_once()
            registration = self.server.session.copy()
            u.close()
            u = self.uploader()
            u.prepare_new_session()  # retry pending registration, no second epoch
            self.server.bad_session_ack = False
            with patch('tools.mobile_gateway.topology_upload.time.time', return_value=1000):
                self.assertEqual(u.run_once()['snapshot_seq'], 1)
            self.assertEqual(self.server.session, registration)
            self.assertEqual(self.server.epoch, 2)
            self.assertEqual(self.server.uploads[-1]['publisher_epoch'], 2)
        finally:
            u.close()

    def test_explicit_new_session_cannot_take_over_newer_epoch(self):
        u = self.uploader()
        try:
            u.run_once()
            self.server.epoch = 2  # another publisher has already taken over
            self.server.session = {'other': True}
            u.prepare_new_session()
            with self.assertRaisesRegex(ValueError, 'HTTP status 409'):
                u.run_once()
            self.assertEqual(self.server.epoch, 2)
            self.assertEqual(len(self.server.uploads), 1)
        finally:
            u.close()

    def test_reject_nonlocal_and_preserve_missing(self):
        with self.assertRaises(ValueError):
            local_source('http://example.com/api/v1/lora/topology')
        f = fixture()
        f['reports'][0]['gps'] = None
        self.assertIsNone(clean_snapshot(f)['reports'][0]['gps'])

    @unittest.skipUnless(os.environ.get('M074_JAVA_PORT'), 'optional local Java integration')
    def test_real_java_endpoint(self):
        port = int(os.environ['M074_JAVA_PORT'])
        config = ('http', '127.0.0.1', port, 'local-test-token', 'java-integration-site')
        u = TopologyUploader(self.state, self.source, config)
        try:
            self.assertEqual(u.run_once()['snapshot_seq'], 1)
            now = time.time()
            with patch('tools.mobile_gateway.topology_upload.time.time', return_value=now - 60):
                with self.assertRaisesRegex(ValueError, 'capture clock regressed'):
                    u.run_once()
                # Upgrade from an older state without a local time watermark: the
                # actual Java service must still reject the regressed timestamp.
                with u.db:
                    u.db.execute('UPDATE topology_publisher SET last_capture_ms=NULL')
                with self.assertRaisesRegex(ValueError, 'HTTP status 409'):
                    u.run_once()
                u.prepare_new_session()
                self.assertEqual(u.run_once()['snapshot_seq'], 1)
        finally:
            u.close()
        view = request_json('http', '127.0.0.1', port, 'GET', '/api/v1/network/topology/latest?site_id=java-integration-site', token='local-test-token')
        self.assertEqual(view['schema'], 'network.topology.view.v1')
        self.assertEqual(view['topology']['reports'][0]['report']['neighbors'][0]['link_source'], 'wifi_host')
        self.assertGreaterEqual(view['topology']['reports'][0]['pc_receive_age_ms'], 42)
        self.assertIsNone(view['topology']['reports'][0]['gps'])

    @unittest.skipUnless(os.environ.get('M074_JAVA_PORT'), 'optional local Java integration')
    def test_real_java_pending_session_and_restart_after_lost_ack(self):
        port = int(os.environ['M074_JAVA_PORT'])
        site = 'java-pending-site'
        config = ('http', '127.0.0.1', port, 'local-test-token', site)
        path = '/api/v1/network/topology/latest?site_id=' + site
        def view():
            return request_json('http', '127.0.0.1', port, 'GET', path, token='local-test-token')
        def restart_process():
            env = os.environ.copy()
            env.update(NETWORK_SERVER_URL='http://127.0.0.1:%d' % port,
                       NETWORK_SITE_ID=site, NETWORK_TOKEN='local-test-token')
            return subprocess.run([sys.executable, '-m', 'tools.mobile_gateway.topology_upload',
                                   '--state', str(self.state), '--source', self.source, '--once'],
                                  env=env, capture_output=True, text=True, timeout=15)
        u = TopologyUploader(self.state, self.source, config)
        try:
            self.assertEqual(u.run_once()['snapshot_seq'], 1)
            old = view()
            self.assertFalse(old['publisher_session_pending'])
            self.assertEqual(old['publisher_epoch'], 1)
            u.prepare_new_session()
            original_post = u._post
            def lose_registration_ack(endpoint, body):
                result = original_post(endpoint, body)
                if endpoint.endswith('/session'):
                    raise OSError('simulated lost registration response')
                return result
            with patch.object(u, '_post', side_effect=lose_registration_ack):
                with self.assertRaises(OSError):
                    u.run_once()
            pending = view()
            self.assertTrue(pending['publisher_session_pending'])
            self.assertEqual(pending['publisher_epoch'], old['publisher_epoch'])
            self.assertEqual(pending['server_received_at_ms'], old['server_received_at_ms'])
            self.assertEqual(pending['captured_at_ms'], old['captured_at_ms'])
            u.close()
            restarted = restart_process()
            self.assertEqual(restarted.returncode, 0, restarted.stdout + restarted.stderr)
            self.assertEqual(json.loads(restarted.stdout)['snapshot_seq'], 1)
            current = view()
            self.assertFalse(current['publisher_session_pending'])
            self.assertEqual(current['publisher_epoch'], 2)
            u = TopologyUploader(self.state, self.source, config)
            original_post = u._post
            def lose_upload_ack(endpoint, body):
                result = original_post(endpoint, body)
                if endpoint.endswith('/topology'):
                    raise OSError('simulated lost upload response')
                return result
            with patch.object(u, '_post', side_effect=lose_upload_ack):
                with self.assertRaises(OSError):
                    u.run_once()
            self.assertEqual(view()['snapshot_seq'], 2)
            u.close()
            restarted = restart_process()
            self.assertEqual(restarted.returncode, 0, restarted.stdout + restarted.stderr)
            self.assertEqual(json.loads(restarted.stdout)['snapshot_seq'], 3)
            u = TopologyUploader(self.state, self.source, config)
            self.assertFalse(view()['publisher_session_pending'])
            self.assertEqual(view()['publisher_epoch'], 2)
            self.assertEqual(view()['snapshot_seq'], 3)
        finally:
            u.close()


if __name__ == '__main__':
    unittest.main()
