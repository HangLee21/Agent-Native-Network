"""Isolated Semtech UDP and HTTP downlink regression; no hardware or fixed ports."""
import base64
import json
import socket
import struct
import sys
import threading
import time
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request
import zlib
from http.server import ThreadingHTTPServer
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from firmware.mid_baseline.field_agent.lora_ref.decoder import encode_frame
from tools.mid_baseline.gateway_probe import topology_server as mod

EUI = bytes.fromhex('b827ebfffe32e2c1')
TARGET = '02:00:00:00:00:02'

class Downlink(unittest.TestCase):
    def test_udp_http_and_receipts(self):
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.bind(('127.0.0.1', 0)); port = probe.getsockname()[1]; probe.close()
        top, stop, fail, fail_ack = mod.Topology(), threading.Event(), threading.Event(), threading.Event()
        class RebuildSocket:
            def __init__(self, *args): self.raw = socket.socket(*args)
            def __getattr__(self, name): return getattr(self.raw, name)
            def sendto(self, packet, addr):
                if packet[3] == 4 and fail_ack.is_set():
                    fail_ack.clear()
                    raise OSError(10051, 'injected PULL_ACK failure')
                return self.raw.sendto(packet, addr)
            def recvfrom(self, size):
                if fail.is_set():
                    fail.clear()
                    raise OSError(10051, 'injected socket failure')
                return self.raw.recvfrom(size)
        worker = threading.Thread(target=mod.udp_loop, args=(top, port, stop),
                                  kwargs={'socket_factory': RebuildSocket}, daemon=True)
        server = ThreadingHTTPServer(('127.0.0.1', 0), mod.handler_for(top))
        http = threading.Thread(target=server.serve_forever, daemon=True)
        up, down, wrong = [socket.socket(socket.AF_INET, socket.SOCK_DGRAM) for _ in range(3)]
        for s in (up, down, wrong): s.bind(('127.0.0.1', 0)); s.settimeout(2)
        worker.start(); http.start()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        base = 'http://127.0.0.1:%d/api/v1/lora/' % server.server_port
        def wait(pred):
            until = time.monotonic() + 3
            while time.monotonic() < until:
                if pred(): return
                time.sleep(.01)
            self.fail('condition timed out')
        def post():
            req = urllib.request.Request(base+'command', data=json.dumps({'target': TARGET, 'operation':'send', 'dst':'02:00:00:00:00:03', 'payload_hex':'0102', 'ttl_ms':10000}).encode(), headers={'Content-Type':'application/json'})
            try: r = opener.open(req, timeout=2)
            except urllib.error.HTTPError as e: r = e
            with r: return r.status, json.load(r)
        def push(raw, version=2):
            pkt = {'data':base64.b64encode(raw).decode(), 'freq':470.5}
            dat = {'rxpk': pkt if version == 1 else [pkt]}
            up.sendto(bytes([version])+b'\x11\x12\x00'+EUI+json.dumps(dat).encode(), ('127.0.0.1', port))
            self.assertEqual(up.recv(64), bytes([version])+b'\x11\x12\x01')
        def commands():
            with opener.open(base+'commands', timeout=2) as r: return json.load(r)['commands']
        def ack(token, eui=EUI, source=down, suffix=b'', version=2):
            source.sendto(bytes([version])+token+b'\x05'+eui+suffix, ('127.0.0.1', port))
        def receipt(cmd, mac=TARGET, boot=1, seq=1, status=2):
            raw = mod.LRA3.pack(b'LRA3',1,3,48,bytes.fromhex(mac.replace(':','')),0,boot,seq,int(cmd['cmd_id'],16),status,42,0,0)
            return raw[:-4]+struct.pack('<I',zlib.crc32(raw[:-4]))
        try:
            wait(lambda: top.worker_state == 'running')
            report = dict(observer_id=TARGET, observer_boot=1, report_seq=1, snapshot_at_ms=10, wifi_group=1, report_period_ms=10000, neighbors=[])
            push(encode_frame(report), version=1); wait(lambda: TARGET in top.reports)
            initial = top.snapshot()['receiver']
            self.assertEqual(initial['gateway_last_push_version'], 1)
            self.assertIsNone(initial['gateway_last_pull_version'])
            self.assertIsNone(initial['gateway_last_pull_age_ms'])
            self.assertFalse(initial['route_ready'])
            self.assertIsNotNone(initial['gateway_last_seen_age_ms'])
            self.assertEqual(post()[0],400)
            down.sendto(b'\x01\x10\x20\x02'+EUI, ('127.0.0.1',port))
            self.assertEqual(down.recv(64), b'\x01\x10\x20\x04')
            wait(lambda: top.snapshot()['receiver']['gateway_last_pull_version'] == 1)
            self.assertFalse(top.snapshot()['receiver']['route_ready'])
            self.assertEqual(post()[0],400)
            fail_ack.set()
            down.sendto(b'\x02\x20\x20\x02'+EUI, ('127.0.0.1',port))
            wait(lambda: top.snapshot()['receiver']['ack_errors'] == 1)
            self.assertEqual(top.snapshot()['receiver']['pull_acks_sent'], 1)
            self.assertFalse(top.snapshot()['receiver']['route_ready'])
            down.sendto(b'\x02\x21\x22\x02'+EUI, ('127.0.0.1',port))
            self.assertEqual(down.recv(64),b'\x02\x21\x22\x04')
            wait(lambda: top.snapshot()['receiver']['pull_acks_sent'] == 2)
            status = top.snapshot()['receiver']
            self.assertEqual(status['pull_data_count'], 3)
            self.assertEqual(status['gateway_last_push_version'], 1)
            self.assertEqual(status['gateway_last_pull_version'], 2)
            self.assertTrue(status['route_ready'])
            self.assertEqual(status['downlink_endpoint'], '%s:%d' % down.getsockname())
            self.assertIsNotNone(status['gateway_last_pull_age_ms'])
            fail.set()
            wait(lambda: top.worker_restarts >= 1 and top.worker_state == 'running')
            self.assertFalse(top.snapshot()['receiver']['route_ready'])
            self.assertIsNone(top.snapshot()['receiver']['downlink_endpoint'])
            self.assertEqual(post()[0],400)
            down.sendto(b'\x02\x21\x23\x02'+EUI, ('127.0.0.1',port))
            self.assertEqual(down.recv(64),b'\x02\x21\x23\x04')
            random_bytes = mod.os.urandom
            def collide(size): return b'\x12\x34' if size == 2 else random_bytes(size)
            with patch.object(mod.os, 'urandom', side_effect=collide):
                code, result = post()
            self.assertEqual(code,200); cmd=result['command']
            data=down.recv(2048); self.assertEqual(data[0],2); self.assertEqual(data[3],3)
            txpk=json.loads(data[4:])['txpk']; self.assertEqual(base64.b64decode(txpk['data']).hex(),cmd['frame_hex'])
            up.settimeout(.1)
            with self.assertRaises(socket.timeout): up.recv(2048)
            up.settimeout(2)
            token=data[1:3]
            ack(token, version=1); ack(token, source=wrong); ack(token, eui=b'\x01'*8); ack(b'\xff\xff' if token != b'\xff\xff' else b'\xfe\xff'); ack(token,suffix=b'{')
            time.sleep(.1); self.assertEqual(commands()[0]['gateway_tx_status'],'pending')
            ack(token); wait(lambda: commands()[0]['gateway_tx_status']=='accepted')
            self.assertTrue(commands()[0]['gateway_tx_restart_window'])
            self.assertEqual(commands()[0]['gateway_tx_error'], 'NONE')
            self.assertEqual(commands()[0]['state'],'sent')
            push(receipt(cmd, mac='02:00:00:00:00:04')); push(receipt(cmd,boot=2)); push(receipt(cmd,seq=2)); time.sleep(.05)
            self.assertEqual(commands()[0]['state'],'sent')
            push(receipt(cmd)); wait(lambda: commands()[0]['state']=='accepted')
            self.assertEqual(top.snapshot()['receiver']['gateway_last_push_version'], 2)
            self.assertEqual(commands()[0]['receipt']['packet_seq'],42)
            with patch.object(mod.os, 'urandom', side_effect=collide):
                code, second = post()
            self.assertEqual(code,200); data=down.recv(2048)
            self.assertNotEqual(data[1:3], token)
            ack(token); time.sleep(.05)
            self.assertEqual(commands()[0]['gateway_tx_status'], 'pending')
            ack(data[1:3],suffix=b'{"txpk_ack":{"error":"TX_FREQ"}}')
            wait(lambda: commands()[0]['gateway_tx_status']=='rejected')
            self.assertEqual(commands()[0]['gateway_tx_error'],'TX_FREQ')
            self.assertTrue(commands()[0]['gateway_tx_restart_window'])
            code, third = post(); self.assertEqual(code,200); data=down.recv(2048)
            with top.lock: top.tx_pending[data[1:3]]['expires'] = time.monotonic() - 1
            self.assertEqual(commands()[0]['gateway_tx_status'],'unknown_timeout')
            ack(data[1:3]); time.sleep(.05)
            self.assertEqual(commands()[0]['gateway_tx_status'],'unknown_timeout')
            down.sendto(b'\x01\x30\x31\x02'+EUI,('127.0.0.1',port))
            self.assertEqual(down.recv(64), b'\x01\x30\x31\x04')
            wait(lambda: top.snapshot()['receiver']['gateway_last_pull_version'] == 1)
            self.assertFalse(top.snapshot()['receiver']['route_ready'])
            self.assertEqual(post()[0],400)
            with top.lock: top.pull_seen_mono -= mod.PULL_ENDPOINT_TTL_S+1
            self.assertEqual(post()[0],400)
            down.sendto(b'\x02\x33\x44\x02'+EUI,('127.0.0.1',port)); down.recv(64)
            with top.lock: top.last_rx_monotonic[TARGET] -= 11
            self.assertEqual(post()[0],400)
            down.sendto(b'\x02\x55\x66\x02'+b'\x01'*8,('127.0.0.1',port)); down.recv(64)
            wait(lambda: top.gateway_eui == '0101010101010101')
            self.assertEqual(post()[0],400)
        finally:
            stop.set(); worker.join(3); server.shutdown(); server.server_close(); http.join(3)
            for s in (up, down, wrong): s.close()

class TokenQuarantine(unittest.TestCase):
    def setUp(self):
        self.top = mod.Topology()
        self.top.tx_ack_trust_after = time.monotonic() - 1
        self.top.worker_state = 'running'
        self.top.gateway_addr = ('127.0.0.1', 12345)
        self.top.gateway_eui = self.top.pull_eui = EUI.hex()
        self.top.last_pull_version = 2
        self.top.pull_ack_ok = True
        self.top.pull_seen_mono = self.top.last_rx_monotonic[TARGET] = time.monotonic()
        self.top.reports[TARGET] = {'report': {'observer_boot': 1, 'report_seq': 1}}
        class Sock:
            def __init__(self): self.packets = []; self.fail = False
            def sendto(self, packet, addr):
                self.packets.append(packet)
                if self.fail: raise OSError('injected send failure')
        self.top.sock = Sock()

    def send(self):
        return mod.send_command(self.top, TARGET, 1, 1, 'send', ttl_ms=10000,
                                dst='02:00:00:00:00:03', payload_hex='01')

    def ack(self, token, suffix=b''):
        mod.handle_tx_ack(self.top, b'\x02'+token+b'\x05'+EUI+suffix, self.top.gateway_addr)

    def test_collision_rejected_timeout_rebuild_and_expiry(self):
        with patch.object(mod.os, 'urandom', side_effect=lambda n: b'\x12\x34' if n == 2 else b'\x01'*n):
            first = self.send(); token = self.top.sock.packets[-1][1:3]
            self.ack(token, b'{"txpk_ack":{"error":"TX_FREQ"}}')
            self.assertEqual(first['gateway_tx_status'], 'rejected')
            second = self.send(); token2 = self.top.sock.packets[-1][1:3]
            self.assertNotEqual(token, token2)
            self.ack(token)
            self.assertEqual(second['gateway_tx_status'], 'pending')
            self.top.tx_pending[token2]['expires'] = time.monotonic() - 1
            with self.top.lock: mod.expire_tx_pending(self.top)
            self.ack(token2)
            self.assertEqual(second['gateway_tx_status'], 'unknown_timeout')
            third = self.send(); token3 = self.top.sock.packets[-1][1:3]
            with self.top.lock: mod.retire_pending(self.top, 'unknown_socket_closed')
            self.ack(token3)
            self.assertEqual(third['gateway_tx_status'], 'unknown_socket_closed')
            self.top.tx_tokens[token] = time.monotonic() - 1
            fourth = self.send()
            self.assertEqual(self.top.sock.packets[-1][1:3], token)
            self.assertEqual(fourth['gateway_tx_status'], 'pending')

    def test_limits_concurrency_and_send_error(self):
        with patch.object(mod.os, 'urandom', side_effect=lambda n: b'\x22\x22' if n == 2 else b'\x02'*n):
            barrier = threading.Barrier(3); results = []; errors = []
            def run():
                try: barrier.wait(); results.append(self.send())
                except Exception as exc: errors.append(exc)
            threads = [threading.Thread(target=run) for _ in range(2)]
            for t in threads: t.start()
            barrier.wait()
            for t in threads: t.join(3)
            self.assertFalse(errors); self.assertEqual(len(results), 2)
            self.assertEqual(len(self.top.tx_pending), 2)
            self.assertEqual(len(set(p[1:3] for p in self.top.sock.packets)), 2)
            with patch.object(mod, 'TX_PENDING_LIMIT', 2):
                with self.assertRaisesRegex(RuntimeError, 'outstanding'): self.send()
            with self.top.lock: mod.retire_pending(self.top, 'unknown_gateway_changed')
            with patch.object(mod, 'TX_TOKEN_RESERVATION_LIMIT', 2):
                with self.assertRaisesRegex(RuntimeError, 'cooldown capacity'): self.send()
            self.top.sock.fail = True
            with self.assertRaises(OSError): self.send()
            failed_token = self.top.sock.packets[-1][1:3]
            self.assertIn(failed_token, self.top.tx_tokens)
            self.assertNotIn(failed_token, self.top.tx_pending)

    def test_gateway_change_retires_token(self):
        with patch.object(mod.os, 'urandom', side_effect=lambda n: b'\x12\x34' if n == 2 else b'\x01'*n):
            command = self.send(); token = self.top.sock.packets[-1][1:3]
            self.top.note_gateway('0101010101010101')
            self.assertEqual(command['gateway_tx_status'], 'unknown_gateway_changed')
            self.assertNotIn(token, self.top.tx_pending)
            self.assertIn(token, self.top.tx_tokens)

    def test_process_restart_window_keeps_raw_ack(self):
        self.top.tx_ack_trust_after = time.monotonic() + mod.TX_TOKEN_QUARANTINE_S
        command = self.send(); token = self.top.sock.packets[-1][1:3]
        rejected = self.send(); token2 = self.top.sock.packets[-1][1:3]
        # The flag describes the command's send time, even when ACK arrives later.
        self.top.tx_ack_trust_after = time.monotonic() - 1
        self.ack(token)
        self.ack(token2, b'{"txpk_ack":{"error":"TOO_LATE"}}')
        self.assertTrue(command['gateway_tx_restart_window'])
        self.assertEqual(command['gateway_tx_status'], 'accepted')
        self.assertEqual(command['gateway_tx_error'], 'NONE')
        self.assertTrue(rejected['gateway_tx_restart_window'])
        self.assertEqual(rejected['gateway_tx_status'], 'rejected')
        self.assertEqual(rejected['gateway_tx_error'], 'TOO_LATE')
        later = self.send()
        self.assertFalse(later['gateway_tx_restart_window'])

if __name__ == '__main__': unittest.main()
