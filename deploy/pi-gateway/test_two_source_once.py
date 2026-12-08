import tempfile
import threading
import unittest
import sqlite3
from pathlib import Path

from scenario_journal import ScenarioJournal
from two_source_once import execute
from remote_execution import Adapters as RealAdapters, ExecutionStore
from remote_worker import Worker

IDENTITY = {'site_id': 'lab_01', 'gateway_id': 'gw_test'}
FLOW1 = {'flow_id': 'flow_001', 'request_id': 'packet_001', 'src': '02:00:00:00:00:01', 'dst': '02:00:00:00:00:02', 'payload_hex': '6869'}
FLOW2 = {'flow_id': 'flow_002', 'request_id': 'packet_002', 'src': '02:00:00:00:00:03', 'dst': '02:00:00:00:00:04', 'payload_hex': '6162'}
RUN = {**IDENTITY, 'run_id': 'run_0001', 'kind': 'two_source_once_v1', 'flows': [FLOW1, FLOW2]}
CLAIM = 'a' * 64

class Monitor:
    def can_execute(self, cmd, modes): return modes == ['tailscale']
    def current(self, modes): return []

class Adapters:
    def __init__(self, missing=None):
        self.barrier = threading.Barrier(2, timeout=2)
        self.sent = []
        self.missing = missing
    def execute(self, cmd, pre_dispatch=None):
        assert pre_dispatch()
        self.sent.append(cmd['request_id'])
        self.barrier.wait()
        return {'status': 'source_accepted', 'origin_boot': 123, 'packet_seq': 7}
    def available(self, modes): return modes
    def destination_receipt(self, cmd, result, diagnostics=None, deadline=None):
        if cmd['request_id'] == self.missing: return None
        return {'origin': cmd['src'], 'origin_boot': result['origin_boot'], 'seq': result['packet_seq'],
                'dst': cmd['dst'], 'payload_hex': cmd['payload_hex'], 'observer': cmd['dst'],
                'observer_boot': 55, 'kind': 'destination_received', 'source': 'reader_cache'}

class TwoSourceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.j = ScenarioJournal(Path(self.temp.name) / 'state.sqlite')
    def tearDown(self):
        self.j.close(); self.temp.cleanup()
    def test_parallel_distinct_receipts_and_no_replay(self):
        adapters = Adapters()
        result = execute(RUN, CLAIM, IDENTITY, self.j, adapters, Monitor())
        self.assertEqual(result['state'], 'completed')
        self.assertCountEqual(adapters.sent, ['packet_001', 'packet_002'])
        observations = [e for e in result['events'] if e['kind'] == 'destination_received']
        self.assertEqual({e['flow_id'] for e in observations}, {'flow_001', 'flow_002'})
        self.assertEqual(execute(RUN, CLAIM, IDENTITY, self.j, adapters, Monitor())['state'], 'completed')
        self.assertEqual(len(adapters.sent), 2)
    def test_missing_destination_is_unknown_and_blocks_next_run(self):
        adapters = Adapters('packet_002')
        result = execute(RUN, CLAIM, IDENTITY, self.j, adapters, Monitor())
        self.assertEqual(result['state'], 'unknown')
        self.assertEqual(sum(e['kind'] == 'destination_received' for e in result['events']), 1)
        with self.assertRaisesRegex(ValueError, 'busy'):
            self.j.reserve('run_0002', {})
    def test_restart_after_claim_never_executes(self):
        self.j.reserve_claim(RUN['run_id'], CLAIM, RUN)
        self.j.recover_interrupted()
        adapters = Adapters()
        self.assertEqual(execute(RUN, CLAIM, IDENTITY, self.j, adapters, Monitor())['state'], 'unknown')
        self.assertEqual(adapters.sent, [])
    def test_same_source_rejected_before_reservation(self):
        invalid = {**RUN, 'flows': [FLOW1, {**FLOW2, 'src': FLOW1['src']}]}
        with self.assertRaises(ValueError): execute(invalid, CLAIM, IDENTITY, self.j, Adapters(), Monitor())
        self.assertIsNone(self.j.snapshot(RUN['run_id']))

    def test_actual_adapter_with_fake_nodes_checks_each_full_receipt(self):
        barrier = threading.Barrier(2, timeout=2)
        sent = []
        class Client:
            nodes = {flow[k]: flow[k] for flow in (FLOW1, FLOW2) for k in ('src', 'dst')}
            def __init__(self, _): pass
            def call(self, mac, cmd, args, request_id, timeout=None):
                if cmd == 'send_manual':
                    sent.append((mac, request_id, args.copy()))
                    barrier.wait()
                    return {'ok': True, 'cmd': 'send', 'node_id': mac, 'origin': mac,
                            'dst': args['dst'], 'origin_boot': 123, 'packet_seq': 7}
                if cmd == 'info': return {'boot_id': 55}
                if cmd == 'cached_find':
                    return {'source': 'reader_cache', 'observer': mac, 'boot_id': 55, 'age_ms': 1,
                            'records': [{**{k:v for k,v in args.items() if k != 'boot_id'},
                                         'kind':'destination_received', 'cursor': 1}]}
                raise AssertionError(cmd)
        adapter = RealAdapters({'tailscale': {'mapping': 'unused'}}, tailnet_factory=Client)
        snapshot = execute(RUN, CLAIM, IDENTITY, self.j, adapter, Monitor())
        self.assertEqual(snapshot['state'], 'completed')
        self.assertEqual(len(sent), 2)
        receipts = [e['receipt'] for e in snapshot['events'] if e['kind'] == 'destination_received']
        self.assertEqual({r['payload_hex'] for r in receipts}, {'6869', '6162'})
        self.assertEqual({r['observer'] for r in receipts}, {FLOW1['dst'], FLOW2['dst']})

    def test_journal_receipt_is_distinct_from_cache_receipt(self):
        class Mixed(Adapters):
            def destination_receipt(self, cmd, result, diagnostics=None, deadline=None):
                if cmd['request_id'] == FLOW1['request_id']:
                    diagnostics['retryable'] = True
                    return None
                return super().destination_receipt(cmd, result, diagnostics, deadline)
            def journal_observation(self, cmd, result, deadline=None):
                return ({'kind':'rx_local', 'source':'packet_events_journal',
                         'observer':cmd['dst'], 'observer_boot':55, 'origin':cmd['src'],
                         'origin_boot':result['origin_boot'], 'seq':result['packet_seq'],
                         'dst':cmd['dst'], 'payload_hex':cmd['payload_hex'],
                         'session':'a'*32, 'ordinal':3, 'received_unix_ms':1}, None)
        result = execute(RUN, CLAIM, IDENTITY, self.j, Mixed(), Monitor())
        self.assertEqual(result['state'], 'completed')
        board = [e for e in result['events'] if e['kind'] == 'board_received']
        cache = [e for e in result['events'] if e['kind'] == 'destination_received']
        self.assertEqual((len(board), len(cache)), (1, 1))
        self.assertEqual(board[0]['receipt']['schema'], 'network.board_rx.v1')
        self.assertEqual(board[0]['receipt']['payload_hex'], FLOW1['payload_hex'])
        self.assertEqual(board[0]['provenance']['ordinal'], 3)

    def test_single_and_dual_share_packet_identity_namespace(self):
        store = ExecutionStore(Path(self.temp.name) / 'executions.sqlite')
        try:
            single = {**IDENTITY, 'transport': 'tailscale', **{k:FLOW1[k] for k in ('request_id','src','dst','payload_hex')}}
            store.execute(single, lambda _: {'status': 'rejected', 'reason': 'test'})
            adapter = Adapters()
            result = execute(RUN, CLAIM, IDENTITY, self.j, adapter, Monitor(), execution_store=store)
            self.assertEqual(result['state'], 'failed_safe')
            self.assertEqual(adapter.sent, [])
            self.assertIsNone(store.db.execute('SELECT 1 FROM remote_execution WHERE request_id=?', ('packet_002',)).fetchone())
        finally: store.close()

    def test_dual_reserves_ids_for_later_single_without_resend(self):
        store = ExecutionStore(Path(self.temp.name) / 'executions.sqlite')
        try:
            adapter = Adapters()
            result = execute(RUN, CLAIM, IDENTITY, self.j, adapter, Monitor(), execution_store=store)
            self.assertEqual(result['state'], 'completed')
            single = {**IDENTITY, 'transport': 'tailscale', **{k:FLOW1[k] for k in ('request_id','src','dst','payload_hex')}}
            called = []
            with self.assertRaisesRegex(ValueError, 'belongs to batch'):
                store.execute(single, lambda _: called.append(True))
            self.assertFalse(called)
        finally: store.close()

    def test_existing_single_store_schema_migrates_without_losing_rows(self):
        path = Path(self.temp.name) / 'old.sqlite'
        db = sqlite3.connect(str(path))
        db.execute('CREATE TABLE remote_execution (request_id TEXT PRIMARY KEY, digest TEXT NOT NULL, status TEXT NOT NULL, result TEXT NOT NULL)')
        db.execute("INSERT INTO remote_execution VALUES ('old_id','digest','unknown','{}')")
        db.commit(); db.close()
        store = ExecutionStore(path)
        try:
            self.assertEqual(store.db.execute("SELECT status,batch_owner FROM remote_execution WHERE request_id='old_id'").fetchone(), ('unknown', None))
        finally: store.close()

    def test_restart_between_two_source_results_preserves_unknown_without_resend(self):
        dbpath=Path(self.temp.name)/'partial.sqlite'
        commands=[{**IDENTITY,'transport':'tailscale',**{k:f[k] for k in ('request_id','src','dst','payload_hex')}} for f in (FLOW1,FLOW2)]
        store=ExecutionStore(dbpath)
        self.j.reserve(RUN['run_id'],{'run':RUN,'claim_id':CLAIM})
        self.j.bind_claim(RUN['run_id'],CLAIM,RUN)
        self.j.record(RUN['run_id'],'claim_persisted',{},state='running',restoration='not_required')
        store.reserve_batch(commands,RUN['run_id'])
        store.complete_reserved(FLOW1['request_id'],{'status':'source_accepted','origin_boot':123,'packet_seq':7})
        store.close();store=ExecutionStore(dbpath)
        try:
            store.recover_inflight();self.j.recover_interrupted()
            rows=store.db.execute('SELECT request_id,status FROM remote_execution ORDER BY request_id').fetchall()
            self.assertEqual(rows,[('packet_001','source_accepted'),('packet_002','unknown')])
            adapter=Adapters()
            self.assertEqual(execute(RUN,CLAIM,IDENTITY,self.j,adapter,Monitor(),execution_store=store)['state'],'unknown')
            self.assertEqual(adapter.sent,[]);self.assertTrue(self.j.blocked())
        finally:store.close()

    def test_claim_and_plan_commit_atomically_before_dispatch(self):
        self.j.db.execute("CREATE TRIGGER fail_claim BEFORE INSERT ON claims BEGIN SELECT RAISE(ABORT,'fixture'); END")
        with self.assertRaises(sqlite3.IntegrityError):self.j.reserve_claim(RUN['run_id'],CLAIM,RUN)
        self.assertIsNone(self.j.snapshot(RUN['run_id']))
        self.assertEqual(self.j.db.execute('SELECT COUNT(*) FROM claims').fetchone()[0],0)
        self.j.db.execute('DROP TRIGGER fail_claim')
        self.j.reserve_claim(RUN['run_id'],CLAIM,RUN)
        self.j.recover_interrupted()
        self.assertEqual(self.j.unknown_claim(),(RUN['run_id'],CLAIM,RUN))
        self.assertEqual(self.j.snapshot(RUN['run_id'])['state'],'unknown')

class WorkerChannelTests(unittest.TestCase):
    def test_resolution_after_lost_reply_and_restart_preserves_packet_ids(self):
        class Cloud:
            calls = 0
            def post(self, *args, **kwargs): self.calls += 1; return {'command': None}
        class Channel:
            fail = True
            def resolution(self, identity, rid, claim, plan):
                self.assert_plan = plan
                if self.fail:
                    self.fail = False
                    raise OSError('lost resolution response')
                return {'run_id':rid,'resolved':True,'state':'resolved_unknown','evidence_ref':'audit-123','resolved_at_ms':12345}
            def event(self, *args): raise AssertionError('resolved server does not accept old events')
            def poll(self, *args): return None
        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp); channel = Channel(); cloud = Cloud()
            worker = Worker(state, IDENTITY, ['tailscale'], cloud, Adapters(), Monitor(), run_channel=channel)
            worker.scenarios.reserve(RUN['run_id'], {'run': RUN, 'claim_id': CLAIM})
            worker.scenarios.bind_claim(RUN['run_id'], CLAIM, RUN)
            worker.scenarios.record(RUN['run_id'], 'claim_persisted', {}, state='running', restoration='not_required')
            worker.executions.reserve_batch([{**IDENTITY,'transport':'tailscale', **{k:f[k] for k in ('request_id','src','dst','payload_hex')}} for f in RUN['flows']], RUN['run_id'])
            worker.close()
            worker = Worker(state, IDENTITY, ['tailscale'], cloud, Adapters(), Monitor(), run_channel=channel)
            try:
                with self.assertRaises(OSError): worker.step()
                self.assertTrue(worker.scenarios.blocked())
                worker.step()
                self.assertEqual(worker.scenarios.snapshot(RUN['run_id'])['state'], 'resolved_unknown')
                self.assertFalse(worker.scenarios.blocked())
                self.assertIsNone(worker.scenarios.next_delivery())
                self.assertEqual(worker.executions.db.execute('SELECT COUNT(*) FROM remote_execution').fetchone()[0], 2)
                worker.step()
                self.assertEqual(cloud.calls, 1)
            finally: worker.close()

    def test_resolution_before_dispatch_creates_permanent_tombstones(self):
        class Channel:
            def resolution(self, identity, rid, claim, plan):
                return {'run_id':rid,'resolved':True,'state':'resolved_unknown','evidence_ref':'audit-123','resolved_at_ms':12345}
            def poll(self, *args): return None
            def event(self, *args): raise AssertionError()
        class Cloud:
            def post(self, *args, **kwargs): return {'command': None}
        with tempfile.TemporaryDirectory() as temp:
            state=Path(temp); journal=ScenarioJournal(state/'remote-scenarios.sqlite')
            journal.reserve(RUN['run_id'], {'run':RUN,'claim_id':CLAIM})
            journal.bind_claim(RUN['run_id'], CLAIM, RUN)
            journal.close()
            worker=Worker(state, IDENTITY, ['tailscale'], Cloud(), Adapters(), Monitor(), run_channel=Channel())
            try:
                worker.step()
                self.assertEqual(worker.scenarios.snapshot(RUN['run_id'])['state'], 'resolved_unknown')
                self.assertEqual(worker.executions.db.execute("SELECT COUNT(*) FROM remote_execution WHERE status='unknown'").fetchone()[0], 2)
                self.assertFalse(worker.scenarios.blocked())
            finally: worker.close()

    def test_resolution_identity_mismatch_never_clears_block(self):
        self_run = dict(RUN)
        with tempfile.TemporaryDirectory() as temp:
            j = ScenarioJournal(Path(temp)/'scenarios.sqlite')
            try:
                j.reserve(self_run['run_id'], {'run':self_run,'claim_id':CLAIM})
                j.bind_claim(self_run['run_id'], CLAIM, self_run)
                j.recover_interrupted()
                response={'run_id':self_run['run_id'],'resolved':True,'state':'resolved_unknown','evidence_ref':'audit-1','resolved_at_ms':100}
                for claim, plan in [('b'*64, self_run), (CLAIM, {**self_run, 'gateway_id':'different'})]:
                    with self.assertRaisesRegex(ValueError, 'identity mismatch'):
                        j.apply_resolution(self_run['run_id'], claim, plan, response)
                self.assertTrue(j.blocked())
            finally: j.close()

    def test_unresolved_scenario_blocks_previously_claimed_single_dispatch(self):
        class Cloud:
            def post(self, *args, **kwargs):
                return {'command': {**IDENTITY, 'transport': 'tailscale',
                                    **{k: FLOW1[k] for k in ('request_id','src','dst','payload_hex')},
                                    'claim_id': CLAIM}}
        with tempfile.TemporaryDirectory() as temp:
            adapters = Adapters()
            worker = Worker(Path(temp), IDENTITY, ['tailscale'], Cloud(), adapters, Monitor())
            try:
                worker.step()
                worker.scenarios.reserve(RUN['run_id'], {'run': RUN, 'claim_id': CLAIM})
                worker.step()
                row = worker.db.execute('SELECT stage,report FROM work').fetchone()
                self.assertEqual(row[0], 'report')
                self.assertIn('scenario_unresolved_before_dispatch', row[1])
                self.assertEqual(adapters.sent, [])
            finally: worker.close()

    def test_disabled_channel_after_restart_does_not_bypass_unknown_run(self):
        class Cloud:
            calls = 0
            def post(self, *args, **kwargs): self.calls += 1; return {'command': None}
        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp)
            journal = ScenarioJournal(state / 'remote-scenarios.sqlite')
            journal.reserve(RUN['run_id'], {'run': RUN, 'claim_id': CLAIM})
            journal.bind_claim(RUN['run_id'], CLAIM, RUN)
            journal.record(RUN['run_id'], 'claim_persisted', {}, state='running', restoration='not_required')
            journal.close()
            cloud = Cloud()
            worker = Worker(state, IDENTITY, ['tailscale'], cloud, Adapters(), Monitor())
            try:
                worker.step()
                self.assertEqual(worker.scenarios.snapshot(RUN['run_id'])['state'], 'unknown')
                self.assertEqual(cloud.calls, 0)
            finally: worker.close()

    def test_worker_events_retry_without_resend_and_then_resumes_poll(self):
        class Cloud:
            calls = 0
            def post(self, *args, **kwargs):
                self.calls += 1
                return {'command': None}
        class Channel:
            offered = True
            fail = True
            seen = []
            def resolution(self, identity, rid, claim, plan): return {'run_id': rid, 'resolved': False}
            def poll(self, identity, modes, nodes):
                if self.offered:
                    self.offered = False
                    return {'run': RUN, 'claim_id': CLAIM}
            def event(self, identity, snapshot, event, claim_id, cursor):
                assert claim_id == CLAIM
                assert 'claim_id' not in event
                self.seen.append(event['seq'])
                if self.fail:
                    self.fail = False
                    raise OSError('ack lost')
                return True
        with tempfile.TemporaryDirectory() as temp:
            channel, cloud, adapters = Channel(), Cloud(), Adapters()
            worker = Worker(Path(temp), IDENTITY, ['tailscale'], cloud, adapters, Monitor(), run_channel=channel)
            try:
                worker.step()
                self.assertEqual(len(adapters.sent), 2)
                with self.assertRaises(OSError): worker.step()
                for _ in range(20):
                    worker.step()
                    if cloud.calls: break
                self.assertGreater(cloud.calls, 0)
                self.assertEqual(channel.seen[:2], [1, 1])
                self.assertEqual(len(adapters.sent), 2)
            finally: worker.close()

    def test_unknown_run_blocks_single_and_new_run_polls(self):
        class Cloud:
            calls = 0
            def post(self, *args, **kwargs): self.calls += 1; return {'command': None}
        class Channel:
            offered = True
            polls = 0
            def resolution(self, identity, rid, claim, plan): return {'run_id': rid, 'resolved': False}
            def poll(self, identity, modes, nodes):
                self.polls += 1
                if self.offered:
                    self.offered = False
                    return {'run': RUN, 'claim_id': CLAIM}
            def event(self, identity, snapshot, event, claim_id, cursor): return True
        with tempfile.TemporaryDirectory() as temp:
            channel, cloud = Channel(), Cloud()
            worker = Worker(Path(temp), IDENTITY, ['tailscale'], cloud, Adapters('packet_002'), Monitor(), run_channel=channel)
            try:
                for _ in range(20): worker.step()
                self.assertEqual(channel.polls, 1)
                self.assertEqual(cloud.calls, 0)
            finally: worker.close()

if __name__ == '__main__': unittest.main()
