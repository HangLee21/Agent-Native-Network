import unittest
from test_seq_guard import Fixture
from test_remote_control import A, B, COMMAND


class PreDispatchDiagnostics(unittest.TestCase):
    def test_missing_destination_logs_reason_without_addresses_or_payload(self):
        fixture = Fixture()
        with fixture.monitor.lock:
            fixture.monitor.snapshot['reports'] = fixture.monitor.snapshot['reports'][:1]
        with self.assertLogs('node_monitor', level='WARNING') as logs:
            self.assertFalse(fixture.monitor.can_execute(COMMAND, ['tailscale']))
        message = '\n'.join(logs.output)
        self.assertIn('stage=before_probe reason=destination_missing', message)
        self.assertNotIn(A, message); self.assertNotIn(B, message)
        self.assertNotIn(COMMAND['payload_hex'], message)

    def test_source_probe_failure_reports_specific_check(self):
        fixture = Fixture()
        fixture.monitor._probe = lambda *_: {'ready':False,'reason':'filter','boot_id':7,'at':fixture.clock()}
        with self.assertLogs('node_monitor', level='WARNING') as logs:
            self.assertFalse(fixture.monitor.can_execute(COMMAND, ['tailscale']))
        self.assertIn('stage=source_probe reason=filter', '\n'.join(logs.output))
        self.assertEqual(fixture.sent, [])

    def test_cached_source_health_reports_precise_unready_reason(self):
        fixture = Fixture()
        with fixture.monitor.lock:
            fixture.monitor.health[A]['ready'] = False
            fixture.monitor.health[A]['reason'] = 'filter'
        with self.assertLogs('node_monitor', level='WARNING') as logs:
            self.assertFalse(fixture.monitor.can_execute(COMMAND, ['tailscale']))
        self.assertIn('stage=before_probe reason=source_probe_filter', '\n'.join(logs.output))
        self.assertEqual(fixture.sent, [])

    def test_source_info_failure_does_not_log_exception_text(self):
        fixture = Fixture()
        def fail(*_): raise OSError('private exception text')
        fixture.monitor.client_factory = fail
        with self.assertLogs('node_monitor', level='WARNING') as logs:
            self.assertFalse(fixture.monitor.can_execute(COMMAND, ['tailscale']))
        message = '\n'.join(logs.output)
        self.assertIn('stage=source_probe reason=exception', message)
        self.assertNotIn('private exception text', message)


if __name__ == '__main__': unittest.main()
