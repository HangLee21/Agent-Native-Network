import unittest
from stage_plan import compile_plan

A='02:00:00:00:00:01'; B='02:00:00:00:00:02'; C='02:00:00:00:00:03'; D='02:00:00:00:00:04'

class StagePlanTests(unittest.TestCase):
    def test_manual_uses_selected_path_once(self):
        p=compile_plan({'mode':'manual','path':[A,B,C]}, {A,B,C})
        self.assertEqual(p['send_policy'], 'once')
        self.assertEqual(p['phases'][0]['expected_allow'][B], [A,C])
        self.assertFalse(p['remote_phase_barrier'])
    def test_shortcut_keeps_relay_and_adds_direct(self):
        p=compile_plan({'mode':'shortcut','origin':C,'relay':B,'dst':A,'interval_ms':1000,
                        'phase_wait_ms':2000,'active_duration_ms':5000}, {A,B,C})
        self.assertEqual(p['phases'][0]['expected_allow'][C], [B])
        self.assertEqual(p['phases'][1]['expected_allow'][C], [A,B])
        self.assertEqual(p['duration_ms'],7000)
    def test_arrival_defers_until_relay_added(self):
        p=compile_plan({'mode':'relay_arrival','origin':C,'relay':B,'dst':A,'interval_ms':1000,
                        'phase_wait_ms':2000,'active_duration_ms':5000}, {A,B,C})
        self.assertFalse(p['phases'][0]['expected_reachable'])
        self.assertTrue(p['phases'][1]['expected_reachable'])
        self.assertEqual(p['phases'][1]['expected_allow'][B],[A,C])
    def test_invalid_or_unconfigured_never_compiles(self):
        for path in ([A,B,A],[A,B,C], [A,'03:00:00:00:00:01']):
            with self.assertRaises(ValueError): compile_plan({'mode':'manual','path':path},{A,B})
    def test_periodic_requires_explicit_interval(self):
        with self.assertRaises(ValueError):
            compile_plan({'mode':'shortcut','origin':A,'relay':B,'dst':C,'phase_wait_ms':2000,'active_duration_ms':5000},{A,B,C})
    def test_handover_has_explicit_gap_and_backup(self):
        p=compile_plan({'mode':'relay_handover','origin':A,'relay':B,'backup':C,'dst':D,
                        'interval_ms':1000,'phase_wait_ms':2000,'gap_ms':1000,'active_duration_ms':5000},{A,B,C,D})
        self.assertEqual([x['expected_reachable'] for x in p['phases']],[True,False,True])
        self.assertEqual(p['phases'][0]['expected_allow'][A],[B])
        self.assertEqual(p['phases'][2]['expected_allow'][A],[C])
        self.assertEqual(p['duration_ms'],8000)

if __name__ == '__main__': unittest.main()
