"""M-064 LRC3 gateway encoding/receipt tests. No UDP, gateway or device I/O."""
import base64
import json
import struct
import sys
import threading
import time
import unittest
from pathlib import Path
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.mid_baseline.gateway_probe import topology_server as ts  # noqa: E402

A = '02:00:00:00:00:01'
B = '02:00:00:00:00:02'


class Lrc3Tests(unittest.TestCase):
    def test_builds_a_bounded_lrc3_with_target_anchor_and_crc(self):
        raw = ts.build_send_command(A, 7, 11, B, b'hello', 5000, 0x1122334455667788)
        self.assertEqual(len(raw), 53)
        self.assertEqual(raw[:4], b'LRC3')
        self.assertEqual(raw[4], 1)
        self.assertEqual(raw[5], 3)
        self.assertEqual(struct.unpack('<H', raw[6:8])[0], 53)
        self.assertEqual(raw[8:14], bytes.fromhex(A.replace(':', '')))
        self.assertEqual(struct.unpack('<I', raw[16:20])[0], 7)
        self.assertEqual(struct.unpack('<I', raw[20:24])[0], 11)
        self.assertEqual(struct.unpack('<Q', raw[24:32])[0], 0x1122334455667788)
        self.assertEqual(struct.unpack('<I', raw[32:36])[0], 5000)
        self.assertEqual(raw[36:42], bytes.fromhex(B.replace(':', '')))
        self.assertEqual(raw[42], 5)
        self.assertEqual(raw[43], 0)
        self.assertEqual(raw[44:49], b'hello')
        self.assertEqual(struct.unpack('<I', raw[49:53])[0], zlib.crc32(raw[:49]))

    def test_payload_limit_and_unicast_rules(self):
        self.assertEqual(len(ts.build_send_command(A, 7, 11, B, b'x' * 124, 1000, 1)), 172)
        with self.assertRaises(ValueError):
            ts.build_send_command(A, 7, 11, B, b'x' * 125, 1000, 1)
        with self.assertRaises(ValueError):
            ts.build_send_command(A, 7, 11, A, b'x', 1000, 1)
        with self.assertRaises(ValueError):
            ts.build_send_command(A, 7, 11, '03:00:00:00:00:02', b'x', 1000, 1)
        with self.assertRaises(ValueError):
            ts.build_send_command(A, 7, 11, B, b'x', 999, 1)

    def test_decodes_lra3_accepted_and_rejected(self):
        raw = ts.build_send_command(A, 7, 11, B, b'hello', 5000, 0x1122334455667788)
        for status, accepted in ((2, True), (3, False)):
            receipt = ts.LRA3.pack(b'LRA3', 1, 3, 48, bytes.fromhex(A.replace(':', '')), 0, 7, 11,
                                   0x1122334455667788, status, 99, 0, 0)
            receipt = receipt[:-4] + struct.pack('<I', zlib.crc32(receipt[:-4]))
            value = ts.decode_receipt(receipt)
            self.assertEqual(value['operation'], 'send')
            self.assertEqual(value['accepted'], accepted)
            self.assertFalse(value['executed'])
            self.assertEqual(value['packet_seq'], 99)
        self.assertNotEqual(raw[:4], receipt[:4])

    def test_lra2_decoding_is_unchanged(self):
        mac = bytes.fromhex(A.replace(':', ''))
        frame = struct.pack('<4sBBH6sHIIQIIII', b'LRA2', 1, 1, 48, mac, 0, 7, 11, 5, 2, 42, 1000, 0)
        frame = frame[:-4] + struct.pack('<I', zlib.crc32(frame[:-4]))
        value = ts.decode_receipt(frame)
        self.assertEqual(value['operation'], 'echo')
        self.assertTrue(value['executed'])
        self.assertEqual(value['value'], 42)

    def test_send_command_emits_a_pull_resp_with_lrc3(self):
        class Sock:
            def __init__(self): self.sent = None
            def sendto(self, packet, address): self.sent = (packet, address)
        topology = ts.Topology()
        topology.worker_state = 'running'
        topology.gateway_addr = ('127.0.0.1', 1680)
        topology.gateway_eui = topology.pull_eui = 'b827ebfffe32e2c1'
        topology.last_pull_version = 2
        topology.pull_ack_ok = True
        topology.pull_seen_mono = topology.last_rx_monotonic[A] = time.monotonic()
        topology.reports[A] = {'report': {'observer_boot': 7, 'report_seq': 11}}
        topology.sock = Sock()
        entry = ts.send_command(topology, A, 7, 11, 'send', ttl_ms=30000, dst=B, payload_hex='6869')
        self.assertEqual(entry['operation'], 'send')
        self.assertEqual(entry['dst'], B)
        self.assertEqual(entry['payload_bytes'], 2)
        packet, address = topology.sock.sent
        self.assertEqual(address, ('127.0.0.1', 1680))
        self.assertEqual(packet[0], 2)
        self.assertEqual(len(packet[1:3]), 2)
        self.assertEqual(packet[3], 3)
        body = json.loads(packet[4:].decode('ascii'))
        frame = base64.b64decode(body['txpk']['data'])
        self.assertEqual(frame[:4], b'LRC3')
        self.assertEqual(body['txpk']['size'], len(frame))
        self.assertEqual(frame[44:46], b'hi')

    def test_claim_receipt_marks_lrc3_accepted_not_executed(self):
        topology = ts.Topology()
        topology.gateway_eui = 'b827ebfffe32e2c1'
        entry = { 'cmd_id': '%016x' % 0x1122334455667788, 'state': 'sent', 'receipt': None,
                  'target': A, 'target_boot': 7, 'report_seq': 11, 'operation': 'send',
                  'gateway_eui': topology.gateway_eui }
        topology.note_command(entry)
        receipt = {'cmd_id': entry['cmd_id'], 'operation': 'send', 'accepted': True, 'executed': False,
                   'packet_seq': 99, 'target': A, 'target_boot': 7, 'report_seq': 11, 'status': 2}
        self.assertIs(topology.claim_receipt(receipt), entry)
        self.assertEqual(entry['state'], 'accepted')
        self.assertEqual(entry['packet_seq'], 99)


if __name__ == '__main__':
    unittest.main()
