"""Portable fake-board contract tests; no real SSH or site files."""
import json
import sqlite3
import tempfile
import threading
import time
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from tools.mobile_gateway import demo_http

NODES=[f'02:00:00:00:00:{i:02x}' for i in range(1,5)]
BODY={'request_id':'phase-test-001','bindings':dict(zip('ABCD',NODES)),
      'payload_hex':'6162','interval_ms':1000,'phase_wait_ms':1000,'active_duration_ms':1000}

class FakeBoard:
    def __init__(self,fail_send=False):
        self.lock=threading.Lock();self.leases={};self.seq={};self.calls=[];self.fail_send=fail_send
    def call(self,mac,cmd,args,rid,timeout=12):
        with self.lock:self.calls.append((mac,cmd))
        if cmd=='info':
            with self.lock: lease=self.leases.get(mac)
            return {'ok':True,'cmd':'info','node_id':mac,'boot_id':42,'link_filter_enabled':lease is not None,
                    'tailnet_control':{'filter_lease_supported':True,'lease_state':'active' if lease else 'none',
                                       'lease_id':lease,'ttl_max_ms':120000}}
        if cmd=='link_filter':
            with self.lock:
                if args.get('clear'):self.leases.pop(mac,None)
                else:self.leases[mac]=args['lease_id']
            return {'ok':True,'cmd':'link_filter','node_id':mac,'link_filter_enabled':not args.get('clear',False)}
        if cmd in ('send','send_manual'):
            if self.fail_send and mac==NODES[0]:raise TimeoutError()
            time.sleep(.03)
            with self.lock:self.seq[mac]=self.seq.get(mac,0)+1;seq=self.seq[mac]
            return {'ok':True,'cmd':'send','node_id':mac,'origin':mac,'origin_boot':42,'dst':args['dst'],'packet_seq':seq}
        if cmd=='cached_find':
            row={k:args[k] for k in ('origin','origin_boot','seq','dst','payload_hex')};row.update(kind='destination_received',cursor=7)
            return {'ok':True,'cmd':cmd,'node_id':mac,'observer':mac,'boot_id':42,'source':'reader_cache',
                    'gap':False,'age_ms':100,'records':[row],'match_count':1,'matches_truncated':False}
        raise ValueError('unsupported')

class DemoTest(unittest.TestCase):
    def test_two_phases_http_receipts_and_cleanup(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            board=FakeBoard();c=demo_http.Coordinator(tmp,lambda:board,receipt_budget=1,receipt_interval=.01)
            server=ThreadingHTTPServer(('127.0.0.1',0),demo_http.make_handler(c));thread=threading.Thread(target=server.serve_forever);thread.start()
            url='http://127.0.0.1:%d/api/v1/demo/multi-phase'%server.server_port
            try:
                req=urllib.request.Request(url,json.dumps(BODY).encode(),{'Content-Type':'application/json'},method='POST')
                with urllib.request.urlopen(req,timeout=5) as response:self.assertEqual(response.status,202)
                deadline=time.monotonic()+7
                while time.monotonic()<deadline:
                    with urllib.request.urlopen(url+'/'+BODY['request_id'],timeout=5) as response:state=json.load(response)
                    if state.get('state')=='completed' and state.get('receipt_collection',{}).get('state')=='complete':break
                    time.sleep(.02)
                self.assertEqual(state['restoration'],'restored');self.assertEqual(board.leases,{})
                self.assertEqual(len([e for e in state['events'] if e['kind']=='source_accepted']),4)
                self.assertEqual(len([e for e in state['events'] if e['kind']=='destination_received']),4)
                self.assertFalse(state['remote_phase_barrier'])
            finally:server.shutdown();server.server_close();thread.join()
    def test_unknown_send_blocks_restart_and_never_retransmits(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            board=FakeBoard(fail_send=True);c=demo_http.Coordinator(tmp,lambda:board,receipt_budget=.1)
            c.start_phase(BODY);deadline=time.monotonic()+5
            while time.monotonic()<deadline and BODY['request_id'] in c.phase_stops:time.sleep(.01)
            status=c.phase_status(BODY['request_id'])
            self.assertTrue(status['recovery_required']);self.assertEqual(status['restoration'],'unknown')
            self.assertEqual(len([x for x in board.calls if x==(NODES[0],'send')]),1)
            with self.assertRaises(ValueError):demo_http.Coordinator(tmp,lambda:board).start_phase({**BODY,'request_id':'phase-next-002'})
    def test_historical_no_finish_does_not_fabricate_restoration(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'phase-old-001.phase.sqlite';db=sqlite3.connect(path)
            db.execute('CREATE TABLE events(seq INTEGER PRIMARY KEY,kind TEXT,value TEXT)')
            db.execute('INSERT INTO events VALUES(1,?,?)',('restoration_started',json.dumps({'kind':'restoration_started'})))
            db.commit();db.close()
            status=demo_http.Coordinator(tmp,lambda:None).phase_status('phase-old-001')
            self.assertEqual(status['state'],'unknown_after_restart')

if __name__=='__main__':unittest.main()
