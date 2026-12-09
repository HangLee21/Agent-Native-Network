import json
import tempfile
import unittest
from pathlib import Path

from one_owner import OneOwner, OwnedWorker
from remote_worker import Worker
from test_one_owner import FakeRunner, SerialInjector
from test_two_source_once import CLAIM, FLOW1, IDENTITY, Monitor, RUN, Adapters as DualAdapters


class Adapter:
    def __init__(self, state):
        self.state, self.calls = state, []

    def available(self, modes): return modes

    def execute(self, command, pre_dispatch=None):
        self.calls.append((command['request_id'], (self.state/'control-guard.pending').exists()))
        assert pre_dispatch()
        return {'status': 'rejected', 'reason': 'synthetic'}


class IdlePollGuardTests(unittest.TestCase):
    def make(self, root, cloud):
        state = root/'workbench'; state.mkdir()
        cloud_state = root/'cloud'; cloud_state.mkdir()
        runner = FakeRunner(SerialInjector(config_path=state/'inject.json'))
        owner = OneOwner(runner)
        adapter = Adapter(state)
        worker = Worker(cloud_state, IDENTITY, ['tailscale'], cloud, adapter, Monitor())
        return state, cloud_state, runner, owner, adapter, worker, OwnedWorker(worker, owner)

    def test_dual_poll_refreshes_node_observation_first(self):
        calls = []
        class Cloud:
            def post(self, path, body, **kwargs):
                calls.append(path)
                return {'command': None}
        class Channel:
            def poll(self, *args):
                calls.append('dual')
                self.assert_fresh()
                return None
        with tempfile.TemporaryDirectory() as tmp:
            _, _, _, _, _, worker, owned = self.make(Path(tmp), Cloud())
            channel = Channel()
            channel.assert_fresh = lambda: self.assertTrue(calls[-2].endswith('wait_ms=0'))
            worker.run_channel = channel
            try:
                owned.step()
                self.assertEqual(calls[1], 'dual')
                self.assertTrue(calls[2].endswith('wait_ms=20000'))
            finally: owned.close()

    def test_refresh_claim_is_persisted_before_dual_poll(self):
        command = {**IDENTITY, 'transport': 'tailscale', **{k: FLOW1[k] for k in ('request_id','src','dst','payload_hex')}, 'claim_id': CLAIM}
        class Cloud:
            def post(self, path, body, **kwargs): return {'command': command}
        class Channel:
            def poll(self, *args): raise AssertionError('dual polled while single is claimed')
        with tempfile.TemporaryDirectory() as tmp:
            state, _, _, _, adapter, worker, owned = self.make(Path(tmp), Cloud())
            worker.run_channel = Channel()
            try:
                owned.step()
                self.assertEqual(worker.db.execute('SELECT stage FROM work').fetchone()[0], 'execute')
                self.assertEqual(adapter.calls, [])
                self.assertFalse((state/'control-guard.pending').exists())
            finally: owned.close()

    def test_empty_poll_never_acquires_a_persistent_guard(self):
        from unittest.mock import patch
        class Cloud:
            def post(self, *args, **kwargs): return {'command': None}
        with tempfile.TemporaryDirectory() as tmp:
            state, _, runner, _, adapter, _, owned = self.make(Path(tmp), Cloud())
            try:
                with patch.object(runner.injector, 'reserve_mobility', side_effect=AssertionError('idle acquired guard')):
                    owned.step()
                self.assertFalse((state/'control-guard.pending').exists())
                self.assertEqual(adapter.calls, [])
            finally: owned.close()

    def test_idle_poll_failure_does_not_leave_execution_guard(self):
        class Cloud:
            def post(self, path, body, **kwargs):
                self.assertion()
                raise OSError('synthetic connection loss')
        with tempfile.TemporaryDirectory() as tmp:
            cloud = Cloud()
            state, _, _, _, adapter, worker, owned = self.make(Path(tmp), cloud)
            cloud.assertion = lambda: self.assertFalse((state/'control-guard.pending').exists())
            try:
                with self.assertRaises(OSError): owned.step()
                self.assertFalse(owned.held)
                self.assertFalse((state/'control-guard.pending').exists())
                self.assertEqual(adapter.calls, [])
                self.assertEqual(worker.db.execute('SELECT count(*) FROM work').fetchone()[0], 0)
            finally: owned.close()

    def test_claim_is_persisted_but_waits_for_existing_local_task(self):
        command = {**IDENTITY, 'transport': 'tailscale', **{k: FLOW1[k] for k in ('request_id','src','dst','payload_hex')}, 'claim_id': CLAIM}
        class Cloud:
            def post(self, path, body, **kwargs):
                if '/poll' in path:
                    self.start_local()
                    return {'command': command}
                return {'request_id': command['request_id'], 'state': body['state']}
        with tempfile.TemporaryDirectory() as tmp:
            cloud = Cloud()
            state, _, runner, owner, adapter, worker, owned = self.make(Path(tmp), cloud)
            cloud.start_local = lambda: owner.start_stage({'request_id':'local_01'})
            try:
                owned.step()
                self.assertEqual(worker.db.execute('SELECT stage FROM work').fetchone()[0], 'execute')
                self.assertEqual(adapter.calls, [])
                with self.assertRaises(Exception): owned.step()
                self.assertEqual(adapter.calls, [])
                runner.restored()
                owned.step()
                self.assertEqual(adapter.calls, [(command['request_id'], True)])
            finally: owned.close()

    def test_restart_after_claim_never_executes_claimed_packet(self):
        command = {**IDENTITY, 'transport': 'tailscale', **{k: FLOW1[k] for k in ('request_id','src','dst','payload_hex')}, 'claim_id': CLAIM}
        class Cloud:
            def post(self, *args, **kwargs): return {'command': command}
        with tempfile.TemporaryDirectory() as tmp:
            state, cloud_state, _, _, adapter, worker, owned = self.make(Path(tmp), Cloud())
            owned.step()
            self.assertFalse((state/'control-guard.pending').exists())
            owned.close()
            restarted = Worker(cloud_state, IDENTITY, ['tailscale'], Cloud(), adapter, Monitor())
            try:
                row = restarted.db.execute('SELECT stage,report FROM work').fetchone()
                self.assertEqual(row[0], 'report')
                self.assertEqual(json.loads(row[1])['state'], 'unknown')
                self.assertEqual(adapter.calls, [])
            finally: restarted.close()

    def test_response_lost_after_server_claim_is_not_replayed(self):
        class Cloud:
            def __init__(self): self.claimed = False
            def post(self, path, body, **kwargs):
                if not self.claimed:
                    self.claimed = True
                    raise OSError('synthetic lost response after claim')
                return {'command': None}  # server retains the original claim
        with tempfile.TemporaryDirectory() as tmp:
            cloud = Cloud()
            state, cloud_state, _, _, adapter, worker, owned = self.make(Path(tmp), cloud)
            try:
                with self.assertRaises(OSError): owned.step()
                self.assertTrue(cloud.claimed)
                self.assertFalse((state/'control-guard.pending').exists())
                self.assertEqual(worker.db.execute('SELECT count(*) FROM work').fetchone()[0], 0)
            finally: owned.close()
            restarted = Worker(cloud_state, IDENTITY, ['tailscale'], cloud, adapter, Monitor())
            try:
                restarted.step()
                self.assertEqual(adapter.calls, [])
                self.assertEqual(restarted.db.execute('SELECT count(*) FROM work').fetchone()[0], 0)
            finally: restarted.close()

    def test_dual_poll_failure_does_not_leave_execution_guard(self):
        class Channel:
            def poll(self, *args): raise OSError('synthetic dual poll failure')
        class Cloud:
            def post(self, path, body, **kwargs):
                if path.endswith('wait_ms=0'): return {'command': None}
                raise AssertionError('unexpected single poll')
        with tempfile.TemporaryDirectory() as tmp:
            state, _, _, _, adapter, worker, owned = self.make(Path(tmp), Cloud())
            worker.run_channel = Channel()
            try:
                with self.assertRaises(OSError): owned.step()
                self.assertFalse((state/'control-guard.pending').exists())
                self.assertFalse(owned.held)
                self.assertEqual(adapter.calls, [])
            finally: owned.close()

    def test_dual_claim_before_execution_becomes_unknown_on_restart(self):
        class Channel:
            def poll(self, *args): return {'run': RUN, 'claim_id': CLAIM}
        class Cloud:
            def post(self, path, body, **kwargs):
                if path.endswith('wait_ms=0'): return {'command': None}
                raise AssertionError('unexpected single poll')
        with tempfile.TemporaryDirectory() as tmp:
            state, cloud_state, _, _, adapter, worker, owned = self.make(Path(tmp), Cloud())
            worker.run_channel = Channel()
            owned.step()
            self.assertFalse((state/'control-guard.pending').exists())
            self.assertEqual(worker.db.execute('SELECT count(*) FROM pending_dual_claim').fetchone()[0], 1)
            self.assertEqual(adapter.calls, [])
            owned.close()
            restarted = Worker(cloud_state, IDENTITY, ['tailscale'], Cloud(), adapter, Monitor(), run_channel=Channel())
            try:
                self.assertEqual(restarted.db.execute('SELECT count(*) FROM pending_dual_claim').fetchone()[0], 0)
                self.assertEqual(restarted.scenarios.snapshot(RUN['run_id'])['state'], 'unknown')
                self.assertEqual(adapter.calls, [])
            finally: restarted.close()

    def test_dual_claim_waits_for_local_task_and_sends_under_guard(self):
        class Channel:
            offered = True
            def poll(self, *args):
                if not self.offered: return None
                self.offered = False
                self.start_local()
                return {'run': RUN, 'claim_id': CLAIM}
        class Cloud:
            def post(self, path, body, **kwargs):
                if path.endswith('wait_ms=0'): return {'command': None}
                raise AssertionError('unexpected single poll')
        with tempfile.TemporaryDirectory() as tmp:
            state, _, runner, owner, _, worker, owned = self.make(Path(tmp), Cloud())
            adapter = DualAdapters()
            actual_execute = adapter.execute
            def guarded_execute(*args, **kwargs):
                self.assertTrue((state/'control-guard.pending').exists())
                return actual_execute(*args, **kwargs)
            adapter.execute = guarded_execute
            worker.adapters = adapter
            channel = Channel(); channel.start_local = lambda: owner.start_stage({'request_id':'local_01'})
            worker.run_channel = channel
            try:
                owned.step()
                self.assertEqual(len(adapter.sent), 0)
                self.assertEqual(worker.db.execute('SELECT count(*) FROM pending_dual_claim').fetchone()[0], 1)
                with self.assertRaises(Exception): owned.step()
                self.assertEqual(len(adapter.sent), 0)
                runner.restored()
                owned.step()
                self.assertCountEqual(adapter.sent, ['packet_001', 'packet_002'])
                self.assertEqual(worker.db.execute('SELECT count(*) FROM pending_dual_claim').fetchone()[0], 0)
            finally: owned.close()


if __name__ == '__main__': unittest.main()
