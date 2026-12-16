"""Offline RHF tests. No real clock, systemd, SSH, DNS or receiver calls."""
import io
import json
import os
from pathlib import Path
import sqlite3
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import ann_clock as ac
import clock_guard as guard
import export_clock
import recorder
import sync
from tools.mobile_gateway import topology_upload as live

BOOT = 'b' * 32
OLD = 'a' * 32
U = guard.US
START = 1797408000 * U
GPS = dict(valid=True, lat_e7=310000000, lon_e7=1210000000, alt_m=102.5)
SAMPLE = dict(schema='lora.topology.v1', source='gateway_udp_lrn1',
              receiver=dict(gateway_observed=True, state='receiving'),
              reports=[dict(report=dict(frame_schema='LRN1', observer_id='unit', neighbors=[]), gps=GPS)])


class Clock(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.root = self.base / 'times'
        self.db = self.base / 'state.db'
        self.args = (str(self.base), str(self.db), 'fake', 'fake', 'example.invalid')
        env = patch.dict(os.environ, ANN_CLOCK_DIR=str(self.root))
        env.start()
        self.addCleanup(env.stop)

    def line(self, tick=U, key=BOOT):
        r = dict(observed_at='1970-01-01T01:00:00+00:00', schema='eora.observation.v1',
                 status='ok', topology=SAMPLE)
        ac.stamp(r, self.root, key, tick)
        return (json.dumps(r) + '\n').encode()

    def anchor(self, t=10*U, delta=0):
        guard.persist(self.root, BOOT, t, START+t+delta)

    def test_sntp(self):
        nonce = b'abcdef12'
        for t in (START, 2300000000 * U):
            ts = struct.pack('!II', (t//U + guard.UNIX_DELTA) % (1<<32), 0)
            packet = b'\x24\x02' + bytes(22) + nonce + ts*2
            self.assertEqual(guard.measure(packet, nonce, U, U+20000), t-U-10000)
            for reply in (b'', b'\xe4'+packet[1:], b'\x23'+packet[1:], b'\x24\0'+packet[2:],
                          packet[:24]+bytes(8)+packet[32:], packet[:32]+bytes(16)):
                with self.assertRaises(ValueError):
                    guard.measure(reply, nonce, U, U+20000)
            with self.assertRaises(ValueError):
                guard.measure(packet, nonce, U, 3*U)

    def test_quorum(self):
        c = guard.consensus
        self.assertIsNone(c([None, ('x', 1), ('x', 2)]))
        self.assertIsNone(c([('x', 1), ('y', U)]))
        self.assertEqual(c([('x', START), ('y', START+20000), ('z', 0)]), START+10000)
        with patch.object(guard, 'probe', side_effect=lambda x:
                          None if x == guard.SOURCES[0] else (x, START)):
            self.assertEqual(guard.reference(), START)

    def test_restart_and_backoff(self):
        s = guard.Supervisor()
        self.assertEqual(s.decide(0, 0, None, True), 'none')
        self.assertEqual(s.decide(U, U, START, True), 'none')
        self.assertEqual(s.decide(2*U, 2*U, None, True), 'none')
        self.assertEqual(s.decide(3*U, 3*U, START, True), 'none')
        self.assertEqual(s.decide(13*U, 13*U, START+500, True), 'restart')
        self.assertEqual(s.decide(14*U, 14*U, None, False), 'none')
        self.assertEqual(s.decide(320*U, 320*U, None, False), 'start')
        self.assertEqual(s.decide(321*U, START+321*U, START, True), 'save')
        self.assertEqual(s.decide(322*U, START+322*U, START, True), 'none')

    def test_no_contact_then_recovery(self):
        with patch.object(guard, 'STATE', self.root), patch.object(guard, 'boot_id', return_value=BOOT), \
             patch.object(guard,'reference', side_effect=[None,START,START,START]), \
             patch.object(guard,'boot_us', side_effect=[U,6*U,16*U,26*U]), \
             patch.object(guard.time,'time_ns', side_effect=[0,0,0,(START+26*U)*1000]), \
             patch.object(guard, 'service', return_value=0) as call, \
             patch.object(guard.time,'sleep', side_effect=[None,None,None,StopIteration]) as sleep, \
             self.assertRaises(StopIteration):
            guard.run()
        self.assertEqual([x.args[0] for x in sleep.call_args_list], [5,10,10,60])
        self.assertEqual([x.args[1] for x in call.call_args_list if x.args[1] != 'is-active'],
                         ['restart','save'])
        self.assertEqual(ac.read_anchor(self.root, BOOT, 'first')['tick_us'], 6*U)

    def test_real_recorder_then_sync(self):
        with patch.object(ac, 'boot_id', return_value=BOOT), patch.object(ac, 'boot_us', return_value=U), \
             patch.object(recorder.signal, 'signal'), patch.object(recorder, 'STOP', False), \
             patch.object(recorder.urllib.request, 'urlopen', return_value=io.BytesIO(json.dumps(SAMPLE).encode())), \
             patch.object(recorder.time, 'sleep', side_effect=recorder.stop):
            self.assertEqual(recorder.record(self.base, 'fake', 1048576, 5), 0)
        path, = self.base.glob('observations-boot-*.jsonl')
        raw = path.read_bytes()
        self.assertEqual(json.loads(raw)[ac.FIELD]['basis'], 'pending')
        with patch.object(sync.subprocess, 'run') as ssh:
            self.assertEqual(sync.once(*self.args), 0)
            ssh.assert_not_called()
            self.anchor()
            ssh.return_value = subprocess.CompletedProcess([], 0, b'{"accepted":true}')
            with self.assertRaises(ValueError):
                sync.once(*self.args)
            first = ssh.call_args.kwargs['input']
            self.anchor(50*U, 1000)
            ssh.return_value = subprocess.CompletedProcess([], 0, b'{"accepted":1}')
            self.assertEqual(sync.once(*self.args), 1)
            self.assertEqual(ssh.call_args.kwargs['input'], first)
            self.assertEqual(sync.once(*self.args), 0)
            result = json.loads(first)
            self.assertEqual(result['topology'], SAMPLE)
            self.assertEqual(result[ac.FIELD]['basis'], 'backfill')
            self.assertEqual(result[ac.FIELD]['wall_at'], json.loads(raw)['observed_at'])
            self.assertEqual(result['observed_at'], (ac.EPOCH+ac.dt.timedelta(microseconds=START+U)).isoformat())
        self.assertEqual(path.read_bytes(), raw)
        db = sqlite3.connect(self.db)
        self.addCleanup(db.close)
        self.assertEqual(db.execute('SELECT offset FROM progress').fetchone(), (len(raw),))

    def test_previous_boot_never_borrowed_or_blocking(self):
        (self.base/'observations-1.jsonl').write_bytes(self.line(key=OLD))
        pending = self.line()
        (self.base/'observations-2.jsonl').write_bytes(pending*201)
        self.anchor()
        def ack(cmd, input, **kwargs):
            n = len(input.splitlines())
            self.assertLessEqual(n, 200)
            return subprocess.CompletedProcess([],0,json.dumps({'accepted':n}).encode())
        with patch.object(sync.subprocess, 'run', side_effect=ack):
            self.assertEqual([sync.once(*self.args) for _ in range(3)], [200, 1, 0])
            guard.persist(self.root, OLD, 5*U, START-86400*U)
            self.assertEqual(sync.once(*self.args), 1)
            self.assertEqual(sync.once(*self.args), 0)

    def test_old_format_and_finalized_stay_exact(self):
        row = b'{"observed_at":"2001-02-03T04:05:06Z"}\n'
        self.assertEqual(ac.for_archive(row, self.root), row)
        self.anchor()
        row = self.line(tick=15*U)
        self.anchor(20*U, 5000)
        self.assertEqual(ac.for_archive(row, self.root), row)
        self.assertEqual(json.loads(self.line(3600*U))[ac.FIELD]['basis'], 'holdover')
        with self.assertRaises(ValueError):
            ac.checked_id('../outside')

    def test_export_all_or_nothing(self):
        source = self.base/'observations-test.jsonl'
        out = self.base/'corrected.jsonl'
        raw = self.line()
        source.write_bytes(raw)
        with self.assertRaises(ac.WaitingForTime):
            export_clock.export(source, self.root, out)
        self.assertFalse(out.exists())
        self.anchor()
        self.assertEqual(export_clock.export(source, self.root, out), 1)
        self.assertEqual(out.read_bytes(), ac.for_archive(raw, self.root))
        self.assertEqual(source.read_bytes(), raw)
        with self.assertRaises(FileExistsError):
            export_clock.export(source, self.root, out)
        with self.assertRaises(ValueError):
            export_clock.export(source, self.root, self.base/'observations-copy.jsonl')

    def test_bad_anchor_and_untrusted_boot(self):
        self.anchor()
        with self.assertRaises(ac.WaitingForTime):
            ac.live_ms(self.root, BOOT, U)
        with self.assertRaises(ac.WaitingForTime):
            ac.live_ms(self.root, OLD, 12*U)
        latest = ac.anchor_path(self.root, BOOT, 'latest')
        latest.write_text('bad', encoding='ascii')
        with self.assertRaises(ac.WaitingForTime):
            ac.live_ms(self.root, BOOT, 15*U)
        self.assertEqual(json.loads(self.line(15*U))[ac.FIELD]['basis'], 'pending')
        self.anchor(20*U)
        self.assertEqual(ac.read_anchor(self.root, BOOT, 'first')['tick_us'], 10*U)
        self.assertEqual(ac.live_ms(self.root, BOOT, 21*U), START//1000+21000)

    def test_wire_cap_with_expansion(self):
        source = self.base/'observations-limit.jsonl'
        r = json.loads(self.line())
        r['padding'] = ''
        r['padding'] = 'x' * (1048576 - len(json.dumps(r, separators=(',',':'))) - 1)
        raw = (json.dumps(r, separators=(',',':'))+'\n').encode()
        self.assertEqual(len(raw), 1048576)
        source.write_bytes(raw * 2)
        self.anchor()
        with patch.object(sync.subprocess,'run',return_value=subprocess.CompletedProcess([],0,b'{"accepted":1}')) as ssh:
            self.assertEqual([sync.once(*self.args) for _ in range(3)], [1,1,0])
            self.assertTrue(all(1048576 < len(call.kwargs['input']) <= 2097152 for call in ssh.call_args_list))

    def test_service_templates(self):
        units = Path(ac.__file__).resolve().parent.parent/'units'
        suffix = '' if (units/'ann-clock.service').exists() else '.in'
        clock = (units/('ann-clock.service'+suffix)).read_text(encoding='utf8')
        self.assertIn('WantedBy=multi-user.target', clock)
        for name in ('sync','recorder','uploader'):
            unit = (units/f'ann-local-{name}.service{suffix}').read_text(encoding='utf8')
            self.assertIn('Wants=ann-clock.service', unit)
            self.assertIn('Environment=ANN_CLOCK_DIR='+str(guard.STATE).replace('\\','/'), unit)

    def test_no_poisoned_sequence_or_wall_time(self):
        up = live.TopologyUploader(self.base/'pub.db', 'http://127.0.0.1:8780/api/v1/lora/topology',
                                   ('http','fake',80,'','lab_test',None))
        self.addCleanup(up.close)
        up.db.execute('UPDATE topology_publisher SET epoch=1')
        up.db.commit()
        def ack(path, body):
            return dict(body, schema='network.topology.ack.v1', server_received_at_ms=START//1000)
        with patch.object(ac, 'boot_id', return_value=BOOT), patch.object(ac, 'boot_us', return_value=12*U) as tick, \
             patch.object(live.time, 'time', return_value=1e13), patch.object(live, 'request_json', return_value=SAMPLE), \
             patch.object(up, '_post', side_effect=ack) as post:
            with self.assertRaises(ac.WaitingForTime):
                up.run_once()
            post.assert_not_called()
            self.anchor()
            up.run_once()
            self.assertEqual(post.call_args.args[1]['captured_at_ms'], START//1000+12000)
            tick.return_value += ac.HOLDOVER_US
            with self.assertRaises(ac.WaitingForTime):
                up.run_once()
            self.assertEqual(up.db.execute('SELECT epoch,seq,last_capture_ms FROM topology_publisher').fetchone(),
                             (1,1,START//1000+12000))
            self.anchor(tick.return_value)
            self.assertEqual(up.run_once()['snapshot_seq'], 2)


if __name__ == '__main__':
    unittest.main(verbosity=2)
