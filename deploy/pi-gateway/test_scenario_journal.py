"""Local journal tests; no network or hardware."""
from pathlib import Path
import tempfile
import unittest

from scenario_journal import ScenarioJournal


class ScenarioJournalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'scenario.sqlite'
        self.journal = ScenarioJournal(self.path)

    def tearDown(self):
        self.journal.close()
        self.temp.cleanup()

    def test_idempotent_request_and_conflict(self):
        j = self.journal
        self.assertTrue(j.reserve('request_1', {'mode': 'two_flow', 'value': 1})['created'])
        self.assertFalse(j.reserve('request_1', {'value': 1, 'mode': 'two_flow'})['created'])
        with self.assertRaisesRegex(ValueError, 'content_conflict'):
            j.reserve('request_1', {'mode': 'two_flow', 'value': 2})
        with self.assertRaisesRegex(ValueError, 'busy'):
            j.reserve('request_2', {'mode': 'single'})

    def test_stop_requires_confirmed_restoration(self):
        j = self.journal
        j.reserve('request_1', {})
        j.record('request_1', 'phase_transitioning', {'phase': 0}, state='running', restoration='armed')
        self.assertTrue(j.request_stop('request_1'))
        with self.assertRaisesRegex(ValueError, 'restoration_unconfirmed'):
            j.record('request_1', 'finished', {}, state='stopped')
        self.assertEqual(j.snapshot('request_1')['state'], 'running')
        j.record('request_1', 'finished', {}, state='stopped', restoration='restored')
        self.assertTrue(j.reserve('request_2', {})['created'])

    def test_interrupted_is_unknown_and_blocks_after_reopen(self):
        self.journal.reserve('request_1', {})
        self.journal.record('request_1', 'dispatch_reserved', {'flow_id': 'flow_1'}, state='running', restoration='armed')
        self.journal.close()
        self.journal = ScenarioJournal(self.path)
        self.assertEqual(self.journal.recover_interrupted(), 1)
        snap = self.journal.snapshot('request_1')
        self.assertEqual((snap['state'], snap['restoration']), ('unknown', 'unknown'))
        self.assertEqual(snap['events'][-1]['kind'], 'process_interrupted')
        with self.assertRaisesRegex(ValueError, 'busy'):
            self.journal.reserve('request_2', {})

    def test_event_pagination_and_reserved_keys(self):
        j = self.journal
        j.reserve('request_1', {})
        first = j.record('request_1', 'source_accepted', {'flow_id': 'flow_1'}, state='running')
        second = j.record('request_1', 'destination_received', {'flow_id': 'flow_1'})
        self.assertEqual(j.snapshot('request_1', after=first)['events'][0]['seq'], second)
        with self.assertRaises(ValueError): j.record('request_1', 'source_accepted', {'kind': 'forged'})

    def test_receipt_can_arrive_after_restore_without_reopening_run(self):
        j = self.journal
        j.reserve('request_1', {})
        j.record('request_1', 'finished', {}, state='completed', restoration='restored')
        j.record('request_1', 'destination_received', {'flow_id': 'flow_1', 'evidence_source': 'reader_cache'})
        self.assertEqual(j.snapshot('request_1')['state'], 'completed')
        with self.assertRaises(ValueError):
            j.record('request_1', 'source_accepted', {'flow_id': 'flow_2'})

    def test_stop_and_duplicate_prevent_new_dispatch_reservations(self):
        j = self.journal
        j.reserve('request_1', {})
        j.record('request_1', 'phase_applied', {}, state='running', restoration='armed')
        j.reserve_dispatch('request_1', 'packet_01', 'flow_001')
        with self.assertRaisesRegex(ValueError, 'already_reserved'):
            j.reserve_dispatch('request_1', 'packet_01', 'flow_002')
        j.request_stop('request_1')
        with self.assertRaisesRegex(ValueError, 'not_dispatchable'):
            j.reserve_dispatch('request_1', 'packet_02', 'flow_001')

    def test_packet_id_cannot_be_reused_in_another_run(self):
        j = self.journal
        j.reserve('request_1', {})
        j.record('request_1', 'started', {}, state='running')
        j.reserve_dispatch('request_1', 'packet_01', 'flow_001')
        j.record('request_1', 'finished', {}, state='completed', restoration='not_required')
        j.reserve('request_2', {})
        j.record('request_2', 'started', {}, state='running')
        with self.assertRaisesRegex(ValueError, 'already_reserved'):
            j.reserve_dispatch('request_2', 'packet_01', 'flow_002')


if __name__ == '__main__': unittest.main()
