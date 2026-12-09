import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


HERE = Path(__file__).resolve().parent


@unittest.skipUnless(os.name == 'posix', 'real process interruption requires POSIX')
class IdlePollProcessTests(unittest.TestCase):
    def test_process_killed_during_empty_poll_does_not_leave_guard(self):
        entered, release = threading.Event(), threading.Event()

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers.get('Content-Length', '0')))
                entered.set()
                release.wait(10)
                try:
                    body = b'{"command":null}'
                    self.send_response(200); self.send_header('Content-Length', str(len(body))); self.end_headers()
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError): pass
            def log_message(self, *args): pass

        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); state = root/'workbench'; state.mkdir(); cloud_state = root/'cloud'; cloud_state.mkdir()
            code = '''
import sys
from pathlib import Path
sys.path.insert(0, 'local-workbench')
from one_owner import OneOwner, OwnedWorker
from test_one_owner import FakeRunner
from tools.mobile_gateway.inject import SerialInjector
from test_two_source_once import IDENTITY, Monitor
from remote_worker import Worker, Cloud
class Adapter:
 def available(self, modes): return modes
 def execute(self, *a, **kw): raise AssertionError('no device call allowed')
state=Path(sys.argv[1]); cloud_state=Path(sys.argv[2])
worker=Worker(cloud_state, IDENTITY, ['tailscale'], Cloud(sys.argv[3], ''), Adapter(), Monitor())
OwnedWorker(worker, OneOwner(FakeRunner(SerialInjector(config_path=state/'inject.json')))).step()
'''
            proc = subprocess.Popen([sys.executable, '-B', '-c', code, str(state), str(cloud_state),
                                     'http://127.0.0.1:%d' % server.server_port], cwd=HERE,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            try:
                self.assertTrue(entered.wait(10), 'worker did not enter HTTP poll')
                self.assertFalse((state/'control-guard.pending').exists())
                proc.kill(); proc.wait(timeout=5)
                self.assertFalse((state/'control-guard.pending').exists())
                with sqlite3.connect(str(cloud_state/'remote-claims.sqlite')) as db:
                    self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
                    self.assertEqual(db.execute('SELECT count(*) FROM work').fetchone()[0], 0)
            finally:
                if proc.poll() is None: proc.kill(); proc.wait(timeout=5)
                if proc.stderr is not None: proc.stderr.close()
                release.set(); server.shutdown(); server.server_close()


if __name__ == '__main__': unittest.main()
