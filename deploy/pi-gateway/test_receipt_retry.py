"""Read-only receipt retries; synthetic nodes, no network or radio."""
import tempfile
import unittest
from pathlib import Path

from remote_execution import Adapters
from remote_worker import Worker
from tailnet_client import TailnetTransientError, TailnetError
from test_remote_control import A, B, COMMAND, IDENTITY, FakeCloud, FakeMonitor, FakeTailnet


class Delayed(FakeTailnet):
    find_count=0
    mode='delayed'
    def call(self,mac,cmd,args,rid,timeout=None):
        if cmd != 'cached_find': return super().call(mac,cmd,args,rid,timeout)
        type(self).find_count += 1
        if self.mode == 'permanent': raise TailnetError('identity mismatch')
        if self.mode == 'transient' and self.find_count == 1: raise TailnetTransientError('timeout')
        if self.mode in ('missing','transient') or self.find_count == 1:
            return {'source':'reader_cache','observer':B,'boot_id':9,'age_ms':2,'records':[],'gap':True}
        return super().call(mac,cmd,args,rid,timeout)


class RetryTests(unittest.TestCase):
    def setUp(self):
        FakeTailnet.calls=[];Delayed.find_count=0;Delayed.mode='delayed'
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.cloud=FakeCloud(COMMAND);self.cloud.fail_result_once=False
        self.adapter=Adapters({'tailscale':{'mapping':'fake','manual_contract_verified':True}},tailnet_factory=Delayed)
        self.worker=Worker(Path(self.tmp.name),IDENTITY,['tailscale'],self.cloud,self.adapter,FakeMonitor())
        self.addCleanup(lambda:self.worker.close())
    def ready(self):
        self.worker.step();self.worker.step();self.worker.step()
        self.worker.db.execute("UPDATE work SET due=0 WHERE stage='observe'")
    def again(self):self.worker.db.execute("UPDATE work SET due=0 WHERE stage='observe'");self.worker.step()
    def test_delayed_observation_restart_stays_unknown(self):
        self.ready();self.worker.step()
        self.assertEqual(self.worker.db.execute('SELECT stage FROM work').fetchone()[0],'observe')
        self.worker.close()
        self.worker=Worker(Path(self.tmp.name),IDENTITY,['tailscale'],self.cloud,self.adapter,FakeMonitor())
        self.worker.step()
        self.assertEqual([x['state'] for x in self.cloud.reports],['submitted','unknown'])
        self.assertEqual(Delayed.find_count,1)
        self.assertEqual(len([x for x in FakeTailnet.calls if x[1]=='send_manual']),1)
    def test_missing_and_transient_are_bounded(self):
        Delayed.mode='transient';self.ready()
        for _ in range(4):self.again()
        self.worker.step()
        self.assertEqual(Delayed.find_count,4)
        self.assertEqual(self.cloud.reports[-1]['state'],'unknown')
        self.assertIn('cache_no_match',self.cloud.reports[-1]['detail'])
        self.assertEqual(len([x for x in FakeTailnet.calls if x[1]=='send_manual']),1)
    def test_identity_failure_not_retried(self):
        Delayed.mode='permanent';self.ready();self.worker.step();self.worker.step()
        self.assertEqual(Delayed.find_count,1)
        self.assertEqual(self.cloud.reports[-1]['state'],'unknown')
        self.assertIn('cache_remote_or_identity_rejected',self.cloud.reports[-1]['detail'])
    def test_expired_window_does_not_resend(self):
        Delayed.mode='missing';self.ready()
        self.worker.db.execute("UPDATE work SET observe_deadline=0 WHERE stage='observe'")
        self.worker.step();self.worker.step()
        self.assertEqual(Delayed.find_count,0)
        self.assertEqual(self.cloud.reports[-1]['state'],'unknown')
        self.assertEqual(len([x for x in FakeTailnet.calls if x[1]=='send_manual']),1)

    def test_crash_after_reservation_no_repeat_after_restart(self):
        self.ready()
        def crash(*a,**k):raise SystemExit('simulated interruption')
        self.adapter.destination_receipt=crash
        with self.assertRaises(SystemExit):self.worker.step()
        self.assertEqual(self.worker.db.execute('SELECT observe_attempts FROM work').fetchone()[0],1)
        self.worker.close();self.worker=Worker(Path(self.tmp.name),IDENTITY,['tailscale'],self.cloud,self.adapter,FakeMonitor())
        self.worker.step()
        self.assertEqual(self.cloud.reports[-1]['state'],'unknown')
        self.assertEqual(len([x for x in FakeTailnet.calls if x[1]=='send_manual']),1)

    def test_wall_clock_rollback_prevents_new_reads(self):
        from unittest.mock import patch
        self.ready();base=self.worker.observe_timing[COMMAND['request_id']][0]
        with patch('remote_worker.time.time',return_value=base-1):self.worker.step()
        self.worker.step()
        self.assertEqual(Delayed.find_count,0)
        self.assertEqual(self.cloud.reports[-1]['state'],'unknown')

    def test_shared_budget_stops_before_second_ssh(self):
        from unittest.mock import patch
        calls=[]
        class Client:
            def __init__(self,_):pass
            def call(self,mac,cmd,args,rid,timeout=None):
                calls.append((cmd,timeout));return {'boot_id':9}
        adapter=Adapters({'tailscale':{'mapping':'fake'}},tailnet_factory=Client)
        diag={}
        with patch('remote_execution.time.monotonic',side_effect=[10,21]):
            self.assertIsNone(adapter.destination_receipt(COMMAND,{'status':'source_accepted','origin_boot':7,'packet_seq':8},diag,deadline=20))
        self.assertEqual(calls,[('info',10)])
        self.assertEqual(diag['reason'],'observation_budget_expired')
    def test_radio_event_and_mismatched_payload_do_not_prove_receipt(self):
        for case in ('rx_local','wrong_payload'):
            class RadioOnly(FakeTailnet):
                def call(self,mac,cmd,args,rid,timeout=None):
                    result=super().call(mac,cmd,args,rid,timeout)
                    if cmd=='cached_find':
                        if case=='rx_local':result['records'][0]['kind']='rx_local'
                        else:result['records'][0]['payload_hex']='ffff'
                    return result
            a=Adapters({'tailscale':{'mapping':'fake','manual_contract_verified':True}},tailnet_factory=RadioOnly)
            diag={}
            self.assertIsNone(a.destination_receipt(COMMAND,{'status':'source_accepted','origin_boot':7,'packet_seq':8},diag))
            self.assertEqual(diag['reason'],'cache_no_match')


if __name__=='__main__':unittest.main()
