import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import unittest
import urllib.request

ROOT = Path(__file__).resolve().parent

class DemoTest(unittest.TestCase):
    def test_loopback_topology_and_synthetic_send(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        env = dict(os.environ, M082_TEST_PORT=str(port))
        process = subprocess.Popen([sys.executable, "-B", str(ROOT / "server.py")], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        base = "http://127.0.0.1:%d" % port
        try:
            deadline = time.monotonic() + 10
            while True:
                try:
                    with urllib.request.urlopen(base + "/studio.html", timeout=1) as response:
                        html = response.read().decode("utf-8")
                        self.assertIn("connect-src 'self'", response.headers.get("Content-Security-Policy"))
                    break
                except OSError:
                    if process.poll() is not None or time.monotonic() > deadline: raise
                    time.sleep(0.05)
            self.assertIn("模拟演示", html)
            with urllib.request.urlopen(base + "/api/v1/network/control/availability") as response:
                availability = json.load(response)
            self.assertEqual(availability["site_id"], "preview_demo")
            self.assertEqual(len(availability["nodes"]), 4)
            request = {"site_id":"preview_demo", "gateway_id":"preview_gateway", "request_id":"test-packet-001", "src":"02:00:00:00:00:03", "dst":"02:00:00:00:00:02", "transport":"tailscale", "payload_hex":"64656d6f"}
            http = urllib.request.Request(base + "/api/v1/network/control/commands", data=json.dumps(request).encode(), headers={"Content-Type":"application/json"}, method="POST")
            with urllib.request.urlopen(http) as response:
                result = json.load(response)
            self.assertEqual(result["state"], "received")
            self.assertEqual(result["receipt"]["observer"], request["dst"])
        finally:
            process.terminate()
            process.wait(timeout=5)

if __name__ == "__main__":
    unittest.main()
