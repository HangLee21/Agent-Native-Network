"""Periodic script, endpoint-specific shortcut, gap and cancellation regressions."""
import json, sys, tempfile, threading, time, unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from test_tailnet_mobility_e2050 import A,B,C,FakePi,script
from tools.mobile_gateway.inject import SerialInjector
from tools.mobile_gateway.mobility import MobilityRunner, prepare_user_plan
from tools.mobile_gateway import mobility as module
from tools.mobile_gateway.mobility_receipts import MobilityEvidence, init_schema, history
from tools.mobile_gateway.packets import PacketStore
from tools.mobile_gateway.tailnet import TailnetError
from tools.mid_baseline.gateway_probe.tailnet_control_cache import RecordCache, read_cache

class Periodic(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup); self.root=Path(self.tmp.name)
        self.pi=FakePi(); cfg=self.root/'inject.json'; cfg.write_text(json.dumps({'schema':'network.inject.v2','transport':'tailscale'}))
        self.store=PacketStore(self.root/'packets.sqlite'); self.injector=SerialInjector(cfg,tailnet_factory=lambda _:self.pi)
        self.runner=MobilityRunner(self.injector,self.store)
        base=script(); base['timeline'][1]['at_s']=2.2
        self.body={'mode':'script','scenario':'shortcut','relay':C,'script':base,'origin':A,'dst':B,'payload_hex':'e4bda0e5a5bd','request_id':'periodic-test-001','interval_ms':1000}
    def tearDown(self):self.runner.close(); self.store.close()
    def wait(self,pred,timeout=8):
        until=time.monotonic()+timeout
        while time.monotonic()<until:
            if pred():return
            time.sleep(.01)
        self.fail(str(self.runner.status()))
    def test_shortcut_rebinds_real_endpoints_and_relay(self):
        # Deliberately reverse preset meaning: 02->03 via 04 in actual H labels.
        body=dict(self.body,origin=A,dst=C,relay=B)
        plan,task=prepare_user_plan(body,self.pi.nodes,124)
        first,second=plan['steps']
        self.assertEqual(first['allow'],{A:[B],B:sorted([A,C]),C:[B]})
        self.assertEqual(second['allow'],{A:sorted([B,C]),B:sorted([A,C]),C:sorted([A,B])})
        self.assertEqual(task['relay'],B)
        for bad in (dict(body,relay=A),dict(body,relay='02:00:00:00:00:99'),{k:v for k,v in body.items() if k!='relay'}):
            with self.assertRaises(ValueError):prepare_user_plan(bad,self.pi.nodes,124)
    def test_script_sends_unique_payloads_in_both_phases_and_stops(self):
        status=self.runner.start_request(self.body); run=status['run_id']
        self.assertEqual((status['send_policy'],status['interval_ms']),('periodic',1000))
        self.assertEqual(status['mobility_protocol'],'network.mobility.v2'); self.assertTrue(status['capabilities']['shortcut_rebind'])
        self.assertTrue(self.runner.start_request(self.body)['replayed'])
        self.wait(lambda:{0,1}<={e.get('phase_index') for e in self.runner.status()['events'] if e['kind']=='packet_submitted'})
        events=self.runner.status()['events']; packets=[e for e in events if e['kind']=='packet_submitted']
        self.assertGreaterEqual(len(packets),2); self.assertEqual(len({p['request_id'] for p in packets}),len(packets))
        self.assertEqual([p['packet_index'] for p in packets],list(range(1,len(packets)+1)))
        self.assertTrue(all(p['payload_hex']==self.body['payload_hex'] and p['delivery']=='unknown' for p in packets))
        applies=[e for e in events if e['kind']=='phase_applied']
        self.assertNotIn(B,applies[0]['expected_allow'][A]); self.assertIn(B,applies[1]['expected_allow'][A])
        self.runner.stop(); self.wait(lambda:self.runner.status()['state']=='completed')
        before=sum(c[1]=='send' for c in self.pi.calls); time.sleep(1.1)
        self.assertEqual(before,sum(c[1]=='send' for c in self.pi.calls)); self.assertFalse(self.pi.active)
        self.assertTrue(self.runner.start_request(self.body)['replayed'])
        persisted=history(self.store,run); self.assertTrue(all(p['phase_index'] is not None and p['packet_index'] is not None for p in persisted['packets']))
        self.assertTrue(all(p['delivery'] in ('unknown','destination_received') for p in persisted['packets']))
    def test_lost_send_response_stops_without_retry(self):
        self.pi.fail_send=True; self.runner.start_request(self.body)
        self.wait(lambda:self.runner.status()['state']=='failed'); count=sum(c[1]=='send' for c in self.pi.calls)
        self.assertEqual(count,1); self.assertFalse(self.pi.active)
        self.assertTrue(self.runner.start_request(self.body)['replayed']); time.sleep(.1)
        self.assertEqual(sum(c[1]=='send' for c in self.pi.calls),count)
    def test_first_unobserved_packet_does_not_prevent_later_distinct_packet(self):
        original=self.pi.call; first=[True]; query_entered=threading.Event(); query_release=threading.Event()
        def no_route_first(mac,cmd,args,rid,*,timeout=None):
            if cmd=='route_packet_events':
                query_entered.set();query_release.wait(4)
                common=dict(node_id=mac,boot_id=12,origin=mac,origin_boot=12,dst=args['dst'],seq=args['seq'],request=55)
                rows=([dict(type='event',session='session1',ordinal=i,event=dict(common,event=kind,monotonic_ms=when,**({'reason':3} if kind=='route_no_route' else {}))) for i,(kind,when) in enumerate((('route_waiting',102),('route_no_route',103)),1)] if args['seq']==1 else [])
                return dict(cmd=cmd,observer=mac,boot_id=12,dst=args['dst'],seq=args['seq'],after_ms=args['after_ms'],session='session1',partial_or_invalid=False,ordinal_gap=False,coverage='unknown',events=rows)
            if cmd=='send' and first[0]:
                first[0]=False; self.pi.calls.append((mac,cmd,dict(args),rid)); self.pi.seq+=1
                self.pi.records[mac].append(dict(cursor=1,at_ms=101,kind='source_admitted',origin=mac,origin_boot=12,seq=self.pi.seq,dst=args['dst'],payload_hex=args['payload_hex']))
                return dict(node_id=mac,ok=True,cmd='send',boot_id=12,origin=mac,dst=args['dst'],origin_boot=12,packet_seq=self.pi.seq)
            return original(mac,cmd,args,rid,timeout=timeout)
        self.pi.call=no_route_first; run=self.runner.start_request(self.body)['run_id']
        try:
            self.assertTrue(query_entered.wait(4))
            self.wait(lambda:len([e for e in self.runner.status()['events'] if e['kind']=='packet_submitted'])>=2)
            query_release.set()
            self.wait(lambda:any(p['packet_index']==2 and p['delivery']=='destination_received' for p in history(self.store,run)['packets']))
            self.wait(lambda:any(p['packet_index']==1 and p['route_observation']=='route_discovery_failed' for p in history(self.store,run)['packets']))
            snapshot=history(self.store,run);packets=sorted(snapshot['packets'],key=lambda p:p['packet_index'])
            self.assertEqual(packets[0]['delivery'],'unknown'); self.assertEqual(packets[1]['delivery'],'destination_received')
            self.assertEqual(snapshot['route_attempts'][0]['coverage'],'unknown')
            self.assertNotEqual(packets[0]['seq'],packets[1]['seq']);self.assertNotEqual(packets[0]['request_id'],packets[1]['request_id'])
            self.runner.stop();self.wait(lambda:self.runner.status()['state']=='completed')
            self.assertFalse(self.pi.active)
        finally:query_release.set()
    def test_stop_during_inflight_send_no_further_packets(self):
        entered=threading.Event(); release=threading.Event(); original=self.pi.call
        def delayed(mac,cmd,args,rid,*,timeout=None):
            if cmd=='send':entered.set(); release.wait(3)
            return original(mac,cmd,args,rid,timeout=timeout)
        self.pi.call=delayed
        try:
            self.runner.start_request(self.body); self.assertTrue(entered.wait(4)); self.runner.stop(); release.set()
            self.wait(lambda:self.runner.status()['state']=='completed'); self.assertEqual(sum(c[1]=='send' for c in self.pi.calls),1)
            self.assertFalse(self.pi.active)
        finally:release.set()
    def test_phase_without_submission_is_explicit(self):
        original=self.pi.call; delayed=[False]
        def slow(mac,cmd,args,rid,*,timeout=None):
            if cmd=='link_filter' and not args.get('clear') and not delayed[0]:delayed[0]=True; time.sleep(.15)
            return original(mac,cmd,args,rid,timeout=timeout)
        self.pi.call=slow; body=dict(self.body); body['script']=script(); body['script']['timeline'][1]['at_s']=.05
        self.runner.start_request(body)
        self.wait(lambda:any(e['kind']=='packet_submitted' for e in self.runner.status()['events']),5)
        events=self.runner.status()['events']
        self.assertTrue(any(e['kind']=='phase_no_submission' and e['phase']==0 for e in events))
        self.assertTrue(all(e['phase_index']==1 for e in events if e['kind']=='packet_submitted'))
        self.runner.stop(); self.wait(lambda:self.runner.status()['state']=='completed')

    def test_phase_expiry_in_source_preflight_does_not_send_old_phase(self):
        original=self.pi.call; delayed=[False]
        def slow(mac,cmd,args,rid,*,timeout=None):
            if mac==A and cmd=='info' and self.injector.lock.locked() and not delayed[0]:
                delayed[0]=True; time.sleep(1.4)
            return original(mac,cmd,args,rid,timeout=timeout)
        self.pi.call=slow; body=dict(self.body); body['script']=script(); body['script']['timeline'][1]['at_s']=1.2
        self.runner.start_request(body)
        self.wait(lambda:any(e['kind']=='packet_submitted' for e in self.runner.status()['events']),6)
        events=self.runner.status()['events']; self.assertTrue(any(e['kind']=='packet_not_sent' and e['phase_index']==0 for e in events))
        self.assertTrue(all(e['phase_index']==1 for e in events if e['kind']=='packet_submitted'))
        self.assertEqual(sum(c[1]=='send' for c in self.pi.calls),1)
        self.runner.stop(); self.wait(lambda:self.runner.status()['state']=='completed'); self.assertFalse(self.pi.active)
    def test_root_id_conflict_on_interval_change(self):
        self.runner.start_request(self.body)
        with self.assertRaisesRegex(ValueError,'another task'):self.runner.start_request(dict(self.body,interval_ms=2000))
        self.runner.stop();self.wait(lambda:self.runner.status()['state']=='completed')

class Gap(unittest.TestCase):
    def test_actual_reader_window_rollover_meta_gap_is_false(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); cache=RecordCache(str(root/'cache.sqlite'))
            cache.accept({'cmd':'info'},dict(cmd='info',ok=True,node_id=B,boot_id=12))
            for start in range(1,521,8):
                rows=[dict(cursor=i,at_ms=i,origin=A,origin_boot=12,seq=i,dst=B,payload_hex='aabb',kind='destination_received') for i in range(start,min(start+8,521))]
                cache.accept({'cmd':'field_records','after':start-1},dict(cmd='field_records',ok=True,node_id=B,boot_id=12,records=rows,after=rows[-1]['cursor'],truncated=False))
            meta=cache.db.execute('SELECT gap FROM meta').fetchone()[0]; cache.db.close(); self.assertEqual(meta,0)
            class Client:
                def call(self,mac,cmd,args,rid,*,timeout=None):
                    result=read_cache(str(root/'cache.sqlite'),dict(request_id=rid,expected_mac=mac,cmd=cmd,args=args))
                    if not result['ok']:raise ValueError(result['error'])
                    return result['reply']
            store=PacketStore(root/'packet.sqlite');init_schema(store); events=[]
            tracker=MobilityEvidence(store,Client(),'e'*32,{B:12},lambda run,kind,**kw:events.append((kind,kw)),baseline_cursors={B:{'cursor':515,'exact':True}},retry_s=.1)
            try:
                tracker.submit(dict(request_id='gap-actual-001',origin=A,origin_boot=12,seq=520,dst=B,payload_hex='aabb',packet_index=1,phase_index=0))
                until=time.monotonic()+4
                while time.monotonic()<until and not any(k=='cache_gap_diagnostic' for k,_ in events):time.sleep(.01)
                gap=next(v for k,v in events if k=='cache_gap_diagnostic')
                self.assertEqual(gap['window_relation'],'pre_run_history_outside_window');self.assertIs(gap['reader_gap_flag'],False)
                self.assertTrue(any(k=='destination_received' and v['record_gap'] for k,v in events))
            finally:tracker.close();store.close()

    def test_window_after_baseline_and_reader_flag_remain_separate(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=PacketStore(Path(tmp)/'packets.sqlite');init_schema(store)
            try:
                for index,(exact,flag,expected) in enumerate(((True,False,'run_window_evicted'),(False,True,'baseline_approximate_window_unknown'))):
                    events=[]
                    class Client:
                        def call(self,mac,cmd,args,rid,*,timeout=None):
                            base=dict(ok=True,cmd=cmd,node_id=mac,observer=mac,boot_id=12,source='reader_cache',age_ms=0,oldest_cursor=100,latest_cursor=200)
                            if cmd=='cached_records':return dict(base,gap=flag,records=[{'cursor':100}],after=100)
                            return dict(base,gap=True,records=[],match_count=0,matches_truncated=False)
                    tracker=MobilityEvidence(store,Client(),('%032x'%(index+1)),{B:12},lambda run,kind,**kw:events.append((kind,kw)),baseline_cursors={B:{'cursor':90,'exact':exact}},retry_s=.1)
                    try:
                        tracker.submit(dict(request_id='window-test-%d'%index,origin=A,origin_boot=12,seq=7,dst=B,payload_hex='aa'))
                        until=time.monotonic()+3
                        while time.monotonic()<until and not events:time.sleep(.01)
                        gap=next(v for k,v in events if k=='cache_gap_diagnostic')
                        self.assertEqual(gap['window_relation'],expected);self.assertIs(gap['reader_gap_flag'],flag)
                        self.assertEqual(gap['coverage_state'],'unknown')
                    finally:tracker.close()
            finally:store.close()

    def test_historical_ring_window_separate_from_reader_gap(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=PacketStore(Path(tmp)/'packets.sqlite');init_schema(store); events=[]
            class Client:
                def call(self,mac,cmd,args,rid,*,timeout=None):
                    base=dict(ok=True,cmd=cmd,node_id=mac,observer=mac,boot_id=12,source='reader_cache',age_ms=0,oldest_cursor=100,latest_cursor=200)
                    if cmd=='cached_records':
                        assert args['after']==99
                        return dict(base,gap=False,records=[{'cursor':100}],after=100)
                    row=dict(cursor=155,at_ms=234,origin=A,origin_boot=12,seq=7,dst=B,payload_hex='aabb',kind='destination_received')
                    return dict(base,gap=True,records=[row],match_count=1,matches_truncated=False)
            tracker=MobilityEvidence(store,Client(),'f'*32,{B:12},lambda run,kind,**kw:events.append((kind,kw)),baseline_cursors={B:{'cursor':150,'exact':True}},retry_s=.1)
            try:
                tracker.submit(dict(request_id='gap-test-001',origin=A,origin_boot=12,seq=7,dst=B,payload_hex='aabb',packet_index=1,phase_index=0))
                until=time.monotonic()+3
                while time.monotonic()<until and not any(x[0]=='cache_gap_diagnostic' for x in events):time.sleep(.01)
                kinds=[x[0] for x in events]; self.assertLess(kinds.index('destination_received'),kinds.index('cache_gap_diagnostic'))
                gap=next(v for k,v in events if k=='cache_gap_diagnostic')
                self.assertEqual(gap['window_relation'],'pre_run_history_outside_window');self.assertIs(gap['reader_gap_flag'],False)
                self.assertEqual(gap['coverage_state'],'unknown')
                result=history(store,'f'*32);self.assertEqual(result['packets'][0]['delivery'],'destination_received')
                self.assertEqual(result['observations'][0]['board_at_ms'],234);self.assertEqual(result['gap_checks'][0]['reader_gap_flag'],0)
            finally:tracker.close();store.close()
if __name__=='__main__':unittest.main()
