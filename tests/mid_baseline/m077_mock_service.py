"""Synthetic loopback service for bridge integration tests only."""
import json
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from tools.mobile_gateway.demo_http import Coordinator,make_handler
from test_demo_m077 import FakeBoard

with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
    board=FakeBoard(); coordinator=Coordinator(temp,lambda:board,receipt_budget=1,receipt_interval=.01)
    server=ThreadingHTTPServer(('127.0.0.1',0),make_handler(coordinator))
    thread=threading.Thread(target=server.serve_forever);thread.start()
    print(json.dumps({'port':server.server_port}),flush=True)
    sys.stdin.readline()
    server.shutdown();server.server_close();thread.join()
