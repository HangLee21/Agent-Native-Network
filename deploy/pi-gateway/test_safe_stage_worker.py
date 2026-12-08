import tempfile
import time
import unittest
from pathlib import Path
from remote_worker import Worker
from test_safe_stage import A,B,C,Client

IDENTITY={'site_id':'lab_01','gateway_id':'gateway_1'}
RUN={**IDENTITY,'run_id':'run_0001','kind':'safe_stage_v1','mode':'manual','path':[A,B,C],
     'payload_hex':'6869','interval_ms':None,'phase_wait_ms':None,'active_duration_ms':None}
class Monitor:
    def current(self,modes): return []
class Adapters:
    def available(self,modes): return modes
class Cloud:
    def post(self,*args,**kwargs): return {'command':None}
class Channel:
    simulation_only=True
    def __init__(self): self.offered=True;self.events=[];self.stops=0
    def poll(self,*args):
        if self.offered:
            self.offered=False
            return {'run':RUN,'claim_id':'a'*64}
    def event(self,identity,snapshot,event,claim,cursor): self.events.append(event);return True
    def resolution(self,identity,rid,claim,plan): return {'run_id':rid,'resolved':False}
    def stop_requested(self,identity,rid,claim): self.stops+=1;return False

class WorkerStageTests(unittest.TestCase):
    def test_worker_two_phases_continue_with_distinct_packets(self):
        class PeriodicChannel(Channel):
            def poll(self,*args):
                if self.offered:
                    self.offered=False
                    return {'run':{**RUN,'mode':'shortcut','interval_ms':1000,'phase_wait_ms':1000,'active_duration_ms':5000},'claim_id':'a'*64}
        with tempfile.TemporaryDirectory() as temp:
            client,channel=Client(),PeriodicChannel()
            w=Worker(Path(temp),IDENTITY,['tailscale'],Cloud(),Adapters(),Monitor(),stage_channel=channel,stage_client=client)
            try:
                w.step();deadline=time.monotonic()+10
                while time.monotonic()<deadline:
                    w.step()
                    if w.stage_thread and not w.stage_thread.is_alive() and w.scenarios.next_delivery() is None: break
                    time.sleep(.005)
                result=w.scenarios.snapshot(RUN['run_id'])
                self.assertEqual((result['state'],result['restoration']),('completed','restored'))
                self.assertEqual([e['phase'] for e in result['events'] if e['kind']=='phase_applied_expected'],[0,1])
                sends=[c for c in client.calls if c[1]=='send_leased']
                self.assertGreaterEqual(len(sends),2)
                self.assertEqual(len({s[3] for s in sends}),len(sends))
            finally:w.close()

    def test_worker_remote_stop_during_periodic_stage_restores(self):
        class StoppingChannel(Channel):
            def __init__(self): super().__init__();self.stop=False
            def poll(self,*args):
                if self.offered:
                    self.offered=False
                    return {'run':{**RUN,'mode':'shortcut','interval_ms':1000,'phase_wait_ms':3000,'active_duration_ms':5000},'claim_id':'a'*64}
            def event(self,identity,snapshot,event,claim,cursor):
                self.events.append(event)
                if event['kind']=='source_accepted': self.stop=True
                return True
            def stop_requested(self,identity,rid,claim): return self.stop
        with tempfile.TemporaryDirectory() as temp:
            client,channel=Client(),StoppingChannel()
            w=Worker(Path(temp),IDENTITY,['tailscale'],Cloud(),Adapters(),Monitor(),stage_channel=channel,stage_client=client)
            try:
                w.step();deadline=time.monotonic()+5
                while time.monotonic()<deadline:
                    w.step()
                    if w.stage_thread and not w.stage_thread.is_alive() and w.scenarios.next_delivery() is None: break
                    time.sleep(.005)
                result=w.scenarios.snapshot(RUN['run_id'])
                self.assertEqual((result['state'],result['restoration']),('stopped','restored'))
                self.assertEqual(len([c for c in client.calls if c[1]=='send_leased']),1)
                self.assertTrue(any(e['kind']=='destination_received' for e in result['events']))
                self.assertFalse(client.filtered)
            finally:w.close()

    def test_worker_claim_executes_manual_and_delivers_real_events(self):
        with tempfile.TemporaryDirectory() as temp:
            client,channel=Client(),Channel()
            w=Worker(Path(temp),IDENTITY,['tailscale'],Cloud(),Adapters(),Monitor(),stage_channel=channel,stage_client=client)
            try:
                w.step()
                deadline=time.monotonic()+5
                while time.monotonic()<deadline:
                    w.step()
                    if w.stage_thread and not w.stage_thread.is_alive() and w.scenarios.next_delivery() is None: break
                    time.sleep(.01)
                result=w.scenarios.snapshot(RUN['run_id'])
                self.assertEqual((result['state'],result['restoration']),('completed','restored'))
                self.assertEqual(len([c for c in client.calls if c[1]=='send_leased']),1)
                self.assertTrue(any(e['kind']=='source_accepted' for e in channel.events))
                self.assertTrue(any(e['kind']=='destination_received' and e['receipt']['source']=='synthetic_fixture' for e in channel.events))
            finally:w.close()
    def test_missing_safe_entry_never_writes(self):
        with tempfile.TemporaryDirectory() as temp:
            client,channel=Client(safe=False),Channel()
            w=Worker(Path(temp),IDENTITY,['tailscale'],Cloud(),Adapters(),Monitor(),stage_channel=channel,stage_client=client)
            try:
                w.step();w.stage_thread.join(timeout=3)
                self.assertEqual(w.scenarios.snapshot(RUN['run_id'])['state'],'failed_safe')
                self.assertFalse([c for c in client.calls if c[1]!='info'])
            finally:w.close()

if __name__=='__main__':unittest.main()
