"""E2-050: no device, no SSH, temporary DB and mock Pi protocol only."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from urllib.parse import urlencode
from http.client import HTTPConnection
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from tools.mobile_gateway.tailnet import TailnetClient, TailnetError
from tools.mobile_gateway.inject import SerialInjector, InjectError
from tools.mobile_gateway.mobility import MobilityRunner, compile_script
from tools.mobile_gateway import mobility as mobility_module
from tools.mobile_gateway.packets import PacketStore
from tools.mobile_gateway.studio import Studio, StudioHandler
from tools.mobile_gateway.server import Gateway

A='02:00:00:00:00:01'; B='02:00:00:00:00:02'; C='02:00:00:00:00:03'; D='02:00:00:00:00:04'

def script():
    return {'name':'test', 'tick_ms':1000, 'nodes':[{'id':'A','mac':A},{'id':'B','mac':B},{'id':'C','mac':C},{'id':'unused','mac':D}],
            'timeline':[{'at_s':0,'links':[['A','C',True,-60],['C','B',True,-62],['A','B',False],['A','unused',False]],'traffic':{'from':'A','to':'B'}},
                        {'at_s':1.2,'links':[['A','B',True],['A','C',False],['C','B',False]]}]}

class FakePi:
    def __init__(self):
        self.nodes={A:'host-a',B:'host-b',C:'host-c'}; self.calls=[]; self.active={}; self.seq=0; self.records={A:[],B:[],C:[]}; self.baseline_enabled=False; self.fail_apply=None; self.fail_release=None; self.fail_send=False; self.boots={A:12,B:12,C:12}; self.lease_supported=True
    def call(self,mac,cmd,args,rid,*,timeout=None):
        self.calls.append((mac,cmd,dict(args),rid))
        base={'node_id':mac,'ok':True,'cmd':cmd,'boot_id':self.boots[mac]}
        if cmd=='info':
            return dict(base,mode='active',radio=True,stopping=False,locked_until_reset=False,link_mode_active='espnow',boot_id=self.boots[mac],monotonic_ms=100,
                        link_filter_enabled=(self.baseline_enabled or mac in self.active),
                        tailnet_control={'filter_lease_supported':self.lease_supported,'lease_state':'active' if mac in self.active else 'none',
                                         'lease_id':self.active.get(mac), 'ttl_max_ms':120000})
        if cmd=='cached_find':
            rows=[row for row in self.records[mac] if all(row.get(k)==args.get(k) for k in ('origin','origin_boot','seq','dst','payload_hex'))]
            return dict(base,observer=mac,source='reader_cache',gap=False,age_ms=0,records=rows[:8],
                        match_count=len(rows),matches_truncated=len(rows)>8)
        if cmd=='route_packet_events':
            raise TailnetError('remote rejected: invalid_or_unsupported_command')
        if cmd=='field_status':
            return dict(base,latest_cursor=max((r['cursor'] for r in self.records[mac]),default=0))
        if cmd=='field_records':
            rows=[x for x in self.records[mac] if x['cursor']>args['after']][:8]
            return dict(base,records=rows,after=rows[-1]['cursor'] if rows else args['after'],truncated=False)
        if cmd=='link_filter':
            if args.get('clear'):
                if self.fail_release==mac: raise TailnetError('simulated restore failure')
                self.active.pop(mac,None); return base
            self.active[mac]=args['lease_id']
            if self.fail_apply==mac: self.fail_apply=None; raise TailnetError('simulated lost reply')
            return base
        if cmd in ('send','send_manual'):
            self.seq+=1
            if self.fail_send: raise TailnetError('outcome unknown')
            row=dict(origin=mac,origin_boot=12,seq=self.seq,dst=args['dst'],kind='destination_received',payload_hex=args['payload_hex'],cursor=len(self.records[args['dst']])+1,at_ms=101)
            self.records[args['dst']].append(row)
            relay=dict(row,kind='relay_received',cursor=len(self.records[C])+1)
            self.records[C].append(relay)
            self.records[C].append(dict(relay,kind='relay_submitted',cursor=len(self.records[C])+1))
            return dict(base,cmd='send',origin=mac,dst=args['dst'],origin_boot=12,packet_seq=self.seq)
        raise AssertionError(cmd)

class TailnetTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='E2050-'); self.addCleanup(self.tmp.cleanup); self.root=Path(self.tmp.name)
        self.mapping=self.root/'tailnet-control.json'; self.mapping.write_text(json.dumps({'schema':'network.tailnet.v1','nodes':{A:'eora-air-02',B:'eora-air-03',C:'eora-air-04'}}))
        self.cfg=self.root/'inject.json'; self.cfg.write_text(json.dumps({'schema':'network.inject.v2','transport':'tailscale','tailnet_config':str(self.mapping)}))
    def test_fixed_ssh_identity_and_timeout_no_retry(self):
        calls=[]
        def runner(argv,**kwargs):
            calls.append((argv,kwargs)); wire=json.loads(kwargs['input'])
            return SimpleNamespace(returncode=0,stdout=json.dumps({'ok':True,'reply':{'node_id':A,'ok':True,'cmd':'info'},'error':None}).encode())
        client=TailnetClient(self.mapping,runner=runner)
        self.assertTrue(client.call(A,'info',{},'request-123')['ok'])
        argv,kw=calls[0]; self.assertEqual(argv[-1],'python3 ~/eora/tailnet_control.py')
        self.assertEqual(argv[-2],'eora-air-02'); self.assertNotIn(A,argv); self.assertNotIn('shell',kw)
        with self.assertRaises(TailnetError): client.call(D,'info',{},'request-123')
        with self.assertRaises(TailnetError): client.call(A,'arbitrary',{},'request-123')
        bad=self.root/'bad.json'; bad.write_text(json.dumps({'schema':'network.tailnet.v1','nodes':{A:'-oProxyCommand=evil'}}))
        with self.assertRaises(TailnetError): TailnetClient(bad)
        def timeout(*a,**k): raise subprocess.TimeoutExpired('ssh',1)
        with self.assertRaisesRegex(TailnetError,'no automatic retry'): TailnetClient(self.mapping,runner=timeout).call(A,'send',{'dst':B,'payload_hex':'01'},'request-123')
        def wrong_identity(*a,**k): return SimpleNamespace(returncode=0,stdout=json.dumps({'ok':True,'reply':{'node_id':B,'ok':True,'cmd':'info'}}).encode())
        with self.assertRaisesRegex(TailnetError,'identity'): TailnetClient(self.mapping,runner=wrong_identity).call(A,'info',{},'request-123')
    def test_script_validation_no_one_way_and_placeholder(self):
        plan=compile_script(script(),{A:'a',B:'b',C:'c'})
        self.assertEqual(set(plan['nodes']),{'A','B','C'})
        self.assertEqual(plan['steps'][0]['allow'][A],[C])
        invalid=script(); invalid['timeline'][0]['links'][0].extend(['a>b'])
        with self.assertRaisesRegex(ValueError,'unidirectional'): compile_script(invalid,{A:'a',B:'b',C:'c'})
        with self.assertRaisesRegex(ValueError,'missing'): compile_script(script(),{A:'a',B:'b'})
    def make_runner(self,pi):
        store=PacketStore(self.root/'packets.sqlite3'); injector=SerialInjector(self.cfg,tailnet_factory=lambda _:pi)
        runner=MobilityRunner(injector,store)
        return store,injector,runner
    def wait(self,pred,timeout=5):
        until=time.monotonic()+timeout
        while time.monotonic()<until:
            if pred(): return
            time.sleep(.02)
        self.fail('condition timed out')
    def test_preflight_unknown_filter_and_partial_write_restored(self):
        pi=FakePi(); pi.baseline_enabled=True; store,injector,runner=self.make_runner(pi)
        try:
            runner.start(script()); self.wait(lambda:runner.status()['state']=='failed')
            self.assertFalse(any(c[1] in ('link_filter','send') for c in pi.calls))
            pi.baseline_enabled=False; pi.lease_supported=False; pi.calls=[]
            runner.start(script()); self.wait(lambda:runner.status()['state']=='failed')
            self.assertIn('filter_restore_unavailable',runner.status()['error'])
            self.assertFalse(any(c[1] in ('link_filter','send') for c in pi.calls))
            pi.lease_supported=True; pi.fail_apply=B; pi.calls=[]
            runner.start(script()); self.wait(lambda:runner.status()['state']=='failed')
            self.assertEqual(runner.status()['restoration'],'failed'); self.assertTrue(injector.status()['busy'])
            self.assertFalse(pi.active); self.assertFalse(any(c[1]=='send' for c in pi.calls))
        finally: runner.close(); store.close()
    def test_mobility_starts_after_large_backlog(self):
        pi=FakePi()
        for mac in (A,B,C): pi.records[mac]=[{'cursor':i} for i in range(1,2001)]
        store,injector,runner=self.make_runner(pi)
        try:
            runner.start(script())
            self.wait(lambda:any(e['kind']=='destination_received' for e in runner.status()['events']),7)
            first_send=next(i for i,c in enumerate(pi.calls) if c[1]=='send')
            self.assertFalse(any(c[1] in ('field_status','field_records') for c in pi.calls[:first_send]))
            self.assertEqual(len([e for e in runner.status()['events'] if e['kind']=='observation_baseline']),3)
            reads=[c for c in pi.calls[first_send+1:] if c[1]=='cached_find']
            self.assertTrue(reads); self.assertTrue(all(c[2]['boot_id']==12 for c in reads))
        finally: runner.close(); store.close()

    def test_script_does_not_wait_for_slow_observation_cursor(self):
        pi=FakePi(); original=pi.call
        def slow(mac,cmd,args,rid,*,timeout=None):
            if cmd in ('field_status','field_records'):time.sleep(2.5)
            return original(mac,cmd,args,rid,timeout=timeout)
        pi.call=slow
        store,injector,runner=self.make_runner(pi)
        try:
            began=time.monotonic();runner.start(script())
            self.wait(lambda:any(c[1]=='send' for c in pi.calls),2)
            self.assertLess(time.monotonic()-began,2)
            self.assertFalse(any(c[1] in ('field_status','field_records') for c in pi.calls))
            self.assertEqual(len([e for e in runner.status()['events'] if e['kind']=='observation_baseline']),3)
        finally: runner.close(); store.close()

    def test_slow_poll_round_robin_does_not_starve_nodes(self):
        pi=FakePi(); original=pi.call
        def slow(mac,cmd,args,rid,*,timeout=None):
            if cmd=='cached_find': time.sleep(.25)
            return original(mac,cmd,args,rid,timeout=timeout)
        pi.call=slow
        store,injector,runner=self.make_runner(pi)
        long_script=script(); long_script['timeline']=long_script['timeline'][:1]
        try:
            runner.start(long_script)
            self.wait(lambda:len([c for c in pi.calls if c[1]=='cached_find'])>=3,12)
            self.assertEqual({c[0] for c in pi.calls if c[1]=='cached_find'}, {A,B,C})
        finally: runner.close(); store.close()

    def test_cache_query_does_not_delay_cleanup_and_can_finish_after_stop(self):
        pi=FakePi(); original=pi.call; entered=threading.Event(); release=threading.Event()
        def slow(mac,cmd,args,rid,*,timeout=None):
            if cmd=='cached_find': entered.set(); release.wait(4)
            return original(mac,cmd,args,rid,timeout=timeout)
        pi.call=slow; store,injector,runner=self.make_runner(pi)
        try:
            run=runner.start(script())['run_id']; self.assertTrue(entered.wait(5))
            start=time.monotonic(); runner.stop(); self.wait(lambda:runner.status()['state']=='completed',2)
            self.assertLess(time.monotonic()-start,1); self.assertFalse(pi.active)
            self.assertFalse(any(e['kind']=='destination_received' for e in runner.status()['events']))
            release.set()
            self.wait(lambda:any(e['kind']=='destination_received' for e in runner.status()['events']),3)
            self.assertTrue(any(r['kind']=='destination_received' for r in runner.evidence_history(run)['observations']))
            self.assertEqual(runner.status()['restoration'],'restored')
        finally: release.set(); runner.close(); store.close()

    def test_new_run_does_not_receive_old_inflight_observations(self):
        pi=FakePi(); original=pi.call; entered=threading.Event(); release=threading.Event()
        def slow(mac,cmd,args,rid,*,timeout=None):
            if cmd=='cached_find' and not release.is_set(): entered.set(); release.wait(4)
            return original(mac,cmd,args,rid,timeout=timeout)
        pi.call=slow; store,injector,runner=self.make_runner(pi)
        try:
            first=runner.start(script())['run_id']; self.assertTrue(entered.wait(5))
            runner.stop(); self.wait(lambda:runner.status()['state']=='completed',2)
            second=runner.start(script())['run_id']; self.assertNotEqual(first,second); release.set()
            self.wait(lambda:any(e['kind']=='destination_received' for e in runner.status()['events']),5)
            current=runner.status(); ids={p['request_id'] for p in runner.evidence_history(second)['packets']}
            self.assertEqual(current['run_id'],second)
            self.assertTrue(all(e.get('request_id') in ids for e in current['events'] if e['kind'] in ('relay_received','destination_received')))
            self.assertEqual(runner.evidence_history(first)['observations'],[])
        finally: release.set(); runner.close(); store.close()

    def test_38_second_plan_matches_multiple_packets_amid_background(self):
        pi=FakePi()
        for mac in (B,C):
            pi.records[mac]=[dict(cursor=i,origin=C,origin_boot=9,seq=i,dst=A,kind='relay_received',payload_hex='aa') for i in range(1,513)]
        plan=script(); plan['timeline'][1]['at_s']=8
        self.assertEqual(compile_script(plan,pi.nodes)['duration_s'],38)
        store,injector,runner=self.make_runner(pi)
        try:
            run=runner.start(plan)['run_id']
            self.wait(lambda:len([e for e in runner.status()['events'] if e['kind']=='packet_submitted'])>=2,6)
            self.wait(lambda:len({e['request_id'] for e in runner.status()['events'] if e['kind']=='destination_received'})>=2,6)
            events=runner.status()['events']; ids={e['request_id'] for e in events if e['kind']=='destination_received'}
            relay={(e['request_id'],e['observer']) for e in events if e['kind']=='relay_received'}
            self.assertTrue(any((rid,C) in relay for rid in ids))
            self.assertTrue(all(e.get('evidence_source')=='reader_cache' for e in events if e['kind'] in ('relay_received','destination_received')))
            saved=runner.evidence_history(run); self.assertGreaterEqual(len(saved['packets']),2)
            self.assertTrue(any(row['observer']==C and row['kind']=='relay_received' for row in saved['observations']))
        finally: runner.close(); store.close()

    def test_real_scheduler_lease_receipts_and_stop(self):
        pi=FakePi(); store,injector,runner=self.make_runner(pi)
        try:
            runner.start(script())
            self.wait(lambda:{'destination_received','relay_received'} <= {e['kind'] for e in runner.status()['events']},7)
            self.assertTrue(any(e['kind']=='phase_applied' for e in runner.status()['events']))
            self.assertTrue(any(e['kind']=='packet_submitted' and e['delivery']=='unknown' for e in runner.status()['events']))
            events=runner.status()['events']; delivered=next(e for e in events if e['kind']=='destination_received')
            self.assertTrue(any(e['kind']=='relay_received' and e['request_id']==delivered['request_id'] for e in events))
            with self.assertRaisesRegex(InjectError,'busy'): injector.send(A,B,'01','request-123')
            runner.stop(); self.wait(lambda:runner.status()['state']=='completed')
            self.assertEqual(runner.status()['restoration'],'restored'); self.assertFalse(pi.active)
            self.assertEqual(runner.status()['completion_reason'],'stopped')
            self.assertTrue(any(c[1]=='link_filter' and c[2].get('ttl_ms')==120000 for c in pi.calls))
            self.assertTrue(any(c[1]=='link_filter' and c[2].get('clear') for c in pi.calls))
            self.assertGreater(store.status()['packets'],0)
        finally: runner.close(); store.close()
    def test_long_phase_renews_same_lease_with_new_requests(self):
        pi=FakePi(); store,injector,runner=self.make_runner(pi)
        long_script=script(); long_script['timeline']=long_script['timeline'][:1]
        try:
            with patch.object(mobility_module,'LEASE_MS',2500), patch.object(mobility_module,'SSH_BOUND_S',.05):
                runner.start(long_script)
                self.wait(lambda:sum(c[0]==A and c[1]=='link_filter' and 'allow' in c[2] for c in pi.calls)>=2,6)
                calls=[c for c in pi.calls if c[0]==A and c[1]=='link_filter' and 'allow' in c[2]]
                self.assertEqual(len({c[2]['lease_id'] for c in calls}),1)
                self.assertEqual(len({c[3] for c in calls}),len(calls))
                runner.stop(); self.wait(lambda:runner.status()['state'] in ('completed','failed'))
                self.assertEqual(runner.status()['restoration'],'restored')
        finally: runner.close(); store.close()
    def test_board_reboot_aborts_and_restores(self):
        pi=FakePi(); store,injector,runner=self.make_runner(pi)
        try:
            runner.start(script()); self.wait(lambda:any(c[1]=='send' for c in pi.calls))
            pi.boots[B]+=1; pi.active.pop(B,None)
            self.wait(lambda:runner.status()['state']=='failed')
            self.assertIn('restarted',runner.status()['error'])
            self.assertFalse(pi.active)
        finally: runner.close(); store.close()
    def test_unconfirmed_restoration_keeps_devices_busy(self):
        pi=FakePi(); store,injector,runner=self.make_runner(pi)
        try:
            runner.start(script()); self.wait(lambda:any(c[1]=='send' for c in pi.calls))
            pi.fail_release=B
            runner.stop(); self.wait(lambda:runner.status()['state']=='failed')
            self.assertEqual(runner.status()['restoration'],'failed')
            self.assertTrue(injector.status()['busy'])
            with self.assertRaisesRegex(InjectError,'busy'): injector.send(A,B,'01','request-123')
            with self.assertRaisesRegex(InjectError,'busy'): runner.start(script())
        finally: runner.close(); store.close()
    def test_studio_dedup_and_mobility_api(self):
        pi=FakePi(); inj=SerialInjector(self.cfg,tailnet_factory=lambda _:pi)
        run=self.root/'run'; run.mkdir()
        state=Studio(run,8791,packets_db=self.root/'api.sqlite3',injector=inj)
        server=Gateway(('127.0.0.1',0),state,run); server.RequestHandlerClass=StudioHandler
        thread=threading.Thread(target=server.serve_forever,daemon=True); thread.start()
        def req(method,path,body=None,origin=None):
            conn=HTTPConnection('127.0.0.1',server.server_port,timeout=5)
            headers={}; raw=None
            if body is not None:
                raw=json.dumps(body).encode(); headers={'Origin':origin or 'http://127.0.0.1:%d'%server.server_port,'Content-Type':'application/json'}
            try: conn.request(method,path,body=raw,headers=headers); r=conn.getresponse(); return r.status,json.loads(r.read())
            finally: conn.close()
        try:
            body={'origin':A,'dst':B,'payload_hex':'6869','request_id':'req-123456'}
            self.assertEqual(req('POST','/api/v1/inject',body)[0],200)
            self.assertEqual(req('POST','/api/v1/inject',body)[0],200)
            self.assertEqual(sum(c[1] in ('send','send_manual') for c in pi.calls),1)
            pi.fail_send=True; unknown=dict(body,request_id='req-unknown01')
            self.assertEqual(req('POST','/api/v1/inject',unknown)[0],503)
            self.assertEqual(req('POST','/api/v1/inject',unknown)[0],409)
            self.assertEqual(sum(c[1] in ('send','send_manual') for c in pi.calls),2)
            pi.fail_send=False
            self.assertEqual(req('POST','/api/v1/mobility/start',{'script':script()},'http://evil.example')[0],403)
            self.assertEqual(req('POST','/api/v1/mobility/start',{'script':script()})[0],400)
            # Fake-only: emulate an operator having independently resolved the unknown send.
            (self.root/'control-guard.pending').unlink()
            code,started=req('POST','/api/v1/mobility/start',{'script':script()}); self.assertEqual(code,200)
            self.assertIn(req('GET','/api/v1/mobility/status')[1]['state'],('running','completed'))
            self.wait(lambda:any(e['kind']=='destination_received' for e in state.mobility.status()['events']),7)
            code,saved=req('GET','/api/v1/mobility/runs/'+started['run_id'])
            self.assertEqual(code,200); self.assertTrue(any(o['observer']==B and o['kind']=='destination_received' for o in saved['observations']))
            self.assertEqual(req('POST','/api/v1/mobility/stop',{})[0],200)
            self.wait(lambda:state.mobility.status()['state'] in ('completed','failed'))
        finally:
            server.shutdown(); server.server_close(); thread.join(3); state.close()

    def test_interop_with_e1_actual_controller_and_restoration_reply(self):
        from tools.mid_baseline.gateway_probe.tailnet_control_core import Controller
        controllers={}; board_filter={m:False for m in (A,B,C)}; calls=[]
        aliases={'eora-air-02':A,'eora-air-03':B,'eora-air-04':C}
        def make_exchange(mac):
            def exchange(command):
                cmd=command['cmd']; calls.append((mac,cmd,dict(command)))
                if cmd=='link_filter': board_filter[mac]=not command.get('clear',False)
                reply={'cmd':cmd,'node_id':mac,'ok':True,'link_filter_enabled':board_filter[mac],'boot_id':23}
                if cmd=='info': reply.update(mode='active',radio=True,stopping=False,locked_until_reset=False,link_mode_active='espnow',boot_id=23)
                if cmd=='field_records': reply.update(records=[],after=command.get('after',0),truncated=False)
                if cmd=='send': reply.update(origin=mac,dst=command['dst'],origin_boot=23,packet_seq=11)
                return reply
            return exchange
        for alias,mac in aliases.items(): controllers[alias]=Controller(str(self.root/(alias+'.sqlite3')),make_exchange(mac))
        def runner(argv,**kwargs):
            reply=controllers[argv[-2]].handle(json.loads(kwargs['input']))
            return SimpleNamespace(returncode=0,stdout=json.dumps(reply).encode())
        client=TailnetClient(self.mapping,runner=runner)
        store=PacketStore(self.root/'e1.sqlite3'); injector=SerialInjector(self.cfg,tailnet_factory=lambda _:client)
        mobility=MobilityRunner(injector,store)
        try:
            mobility.start(script())
            self.wait(lambda:any(e['kind']=='packet_submitted' for e in mobility.status()['events']))
            mobility.stop(); self.wait(lambda:mobility.status()['state'] in ('completed','failed'))
            self.assertEqual(mobility.status()['state'],'completed',mobility.status())
            self.assertEqual(mobility.status()['restoration'],'restored')
            self.assertTrue(all(not x for x in board_filter.values()))
            self.assertTrue(any(c[1]=='send' for c in calls))
        finally:
            mobility.close(); store.close()
            for controller in controllers.values(): controller.db.close()

    def test_actual_engineering_bridge_to_studio(self):
        pi=FakePi(); inj=SerialInjector(self.cfg,tailnet_factory=lambda _:pi)
        run=self.root/'bridge-run'; run.mkdir()
        state=Studio(run,8791,packets_db=self.root/'bridge.sqlite3',injector=inj)
        class LocalGateway(Gateway):
            def handle_error(self,request,client_address):
                if not isinstance(sys.exc_info()[1],ConnectionResetError):
                    super().handle_error(request,client_address)
        server=LocalGateway(('127.0.0.1',0),state,run); server.RequestHandlerClass=StudioHandler
        worker=threading.Thread(target=server.serve_forever,daemon=True); worker.start()
        patcher=patch.dict(os.environ, {'LOCAL_WORKBENCH_NONCE':'synthetic-test-nonce'})
        patcher.start();self.addCleanup(patcher.stop)
        bridge_env=os.environ.copy();bridge_env.update(LOCAL_WORKBENCH_STUDIO_PORT=str(server.server_port),
            LOCAL_WORKBENCH_STUDIO_PID=str(os.getpid()),LOCAL_WORKBENCH_DEMO_PORT='0',LOCAL_WORKBENCH_DEMO_PID='0')
        module=(Path(__file__).resolve().parents[2]/'scripts/network-studio/engineering-relay.mjs').as_uri()
        js='import {createServer} from "node:http"; import {engineeringHandler} from '+json.dumps(module)+'; let s=createServer(engineeringHandler); s.listen(0,"127.0.0.1",()=>console.log(s.address().port));'
        bridge=subprocess.Popen(['node','--input-type=module','-e',js],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,env=bridge_env)
        try:
            port=int(bridge.stdout.readline().strip())
            def action(path,body):
                query=urlencode({'base':'http://127.0.0.1:%d'%server.server_port,'resource':path})
                conn=HTTPConnection('127.0.0.1',port,timeout=8)
                try:
                    conn.request('POST','/__baseline_engineering?'+query,body=json.dumps(body),headers={'Content-Type':'application/json','Origin':'http://127.0.0.1:%d'%port,'X-Baseline-Engineering':'operator'})
                    result=conn.getresponse(); return result.status,json.loads(result.read())
                finally: conn.close()
            self.assertEqual(action('/api/v1/mobility/start',{'script':script()})[0],200)
            self.wait(lambda:any(c[1]=='send' for c in pi.calls))
            self.assertEqual(action('/api/v1/mobility/stop',{})[0],200)
            self.wait(lambda:state.mobility.status()['state'] in ('completed','failed'))
            self.assertEqual(state.mobility.status()['restoration'],'restored')
            old={'mode':'script','script':script(),'origin':A,'dst':B,'payload_hex':'0102','request_id':'legacy-browser-001'}
            before=sum(c[1] in ('send','link_filter') for c in pi.calls)
            conn=HTTPConnection('127.0.0.1',server.server_port,timeout=5)
            try:
                conn.request('POST','/api/v1/mobility/start',body=json.dumps(old),headers={'Content-Type':'application/json','Origin':'http://127.0.0.1:%d'%server.server_port})
                response=conn.getresponse();self.assertEqual(response.status,400);response.read()
            finally:conn.close()
            self.assertEqual(action('/api/v1/mobility/start',old)[0],400)
            self.assertEqual(sum(c[1] in ('send','link_filter') for c in pi.calls),before)
            with state.packets.lock:
                self.assertIsNone(state.packets.db.execute('SELECT 1 FROM injection_guard WHERE request_id=?',(old['request_id'],)).fetchone())
            new=dict(old,request_id='periodic-bridge-001',interval_ms=1000,scenario='shortcut',relay=C)
            code,result=action('/api/v1/mobility/start',new);self.assertEqual(code,200)
            self.assertEqual((result['send_policy'],result['interval_ms']),('periodic',1000))
            self.assertEqual(action('/api/v1/mobility/stop',{})[0],200)
            self.wait(lambda:state.mobility.status()['state'] in ('completed','failed'))
            arrival=dict(old,request_id='arrival-bridge-001',interval_ms=60000,scenario='relay_arrival',relay=C,phase_wait_ms=1000,active_duration_ms=5000)
            before=sum(c[1]=='send' for c in pi.calls)
            code,result=action('/api/v1/mobility/start',arrival);self.assertEqual(code,200)
            self.assertTrue(result['capabilities']['relay_arrival_rebind'])
            self.assertTrue(result['capabilities']['relay_arrival_timing']);self.assertTrue(result['capabilities']['progress_v1'])
            self.assertEqual((result['phase_wait_ms'],result['active_duration_ms'],result['interval_ms']),(1000,5000,60000))
            self.assertIn(result['progress']['stage'],('preparing','configuring','waiting'))
            self.wait(lambda:any(e['kind']=='packet_deferred' for e in state.mobility.status()['events']))
            self.assertEqual(sum(c[1]=='send' for c in pi.calls),before)
            self.wait(lambda:any(e['kind']=='packet_submitted' and e.get('phase_index')==1 for e in state.mobility.status()['events']),6)
            self.assertEqual(action('/api/v1/mobility/stop',{})[0],200)
            self.wait(lambda:state.mobility.status()['state'] in ('completed','failed'))
            self.assertFalse(pi.active)
        finally:
            if bridge.poll() is None: bridge.terminate()
            bridge.wait(timeout=5); bridge.stdout.close(); bridge.stderr.close()
            server.shutdown(); server.server_close(); worker.join(3); state.close()

if __name__=='__main__': unittest.main()
