import json,sqlite3,tempfile,unittest
from pathlib import Path
from startup_preflight import check,NAMES

def journals(root):
    sql=('CREATE TABLE work(request_id TEXT,claim_id TEXT,command TEXT,stage TEXT,report TEXT)',
         'CREATE TABLE remote_execution(request_id TEXT,digest TEXT,status TEXT,result TEXT,batch_owner TEXT)',
         'CREATE TABLE runs(request_id TEXT,state TEXT,restoration TEXT);CREATE TABLE dispatches(request_id TEXT,packet_id TEXT);CREATE TABLE events(request_id TEXT,seq INTEGER);CREATE TABLE delivery(request_id TEXT,ack_seq INTEGER)',
         'CREATE TABLE stage(id TEXT,state TEXT);CREATE TABLE stage_events(ack INTEGER);CREATE TABLE stage_packets(id TEXT,state TEXT)')
    for name,query in zip(NAMES,sql):
        db=sqlite3.connect(str(root/name));db.executescript(query);db.close()

class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);journals(self.root)
    def edit(self,name,query,args=()):
        db=sqlite3.connect(str(self.root/name));db.execute(query,args);db.commit();db.close()
    def test_clean_and_unknown(self):
        self.assertFalse(check(self.root)['hold'])
        cmd={'request_id':'a','site_id':'site','gateway_id':'gw','transport':'tailscale','src':'02:00:00:00:00:01','dst':'02:00:00:00:00:02','payload_hex':'01'}
        report={'site_id':'site','gateway_id':'gw','claim_id':'a'*64,'state':'unknown','detail':'x','source':None,'receipt':None}
        self.edit(NAMES[0],'INSERT INTO work VALUES(?,?,?,?,?)',('a','a'*64,json.dumps(cmd),'done',json.dumps(report)))
        self.assertTrue(check(self.root)['hold'])
    def test_invalid_reports_and_each_unfinished_stage(self):
        for stage,report in [('done',None),('done','{}'),('done','{"state":"submitted"}'),('done','broken'),('execute',None),('report',None),('observe',None)]:
            with self.subTest(stage=stage,report=report):
                self.edit(NAMES[0],'DELETE FROM work')
                cmd={'request_id':'a','site_id':'site','gateway_id':'gw','transport':'tailscale','src':'02:00:00:00:00:01','dst':'02:00:00:00:00:02','payload_hex':'01'}
                self.edit(NAMES[0],'INSERT INTO work VALUES(?,?,?,?,?)',('a','a'*64,json.dumps(cmd),stage,report))
                with self.assertRaises((ValueError,TypeError)):check(self.root)
    def test_unfinished_and_orphan_ledgers_fail_closed(self):
        for name,query in [(NAMES[1],"INSERT INTO remote_execution VALUES('x','hash','dispatching','{}',NULL)"),
                           (NAMES[1],"INSERT INTO remote_execution VALUES('x','hash','source_accepted','{}',NULL)"),
                           (NAMES[2],"INSERT INTO runs VALUES('x','running','armed')"),
                           (NAMES[3],"INSERT INTO stage VALUES('x','running')")]:
            with self.subTest(query=query):
                self.edit(name,query)
                with self.assertRaises(ValueError):check(self.root)
                table={'remote-executions.sqlite':'remote_execution','remote-scenarios.sqlite':'runs','remote-workbench-stage.sqlite':'stage'}[name]
                self.edit(name,'DELETE FROM '+table)
    def test_missing_corrupt_or_partial_and_explicit_empty(self):
        (self.root/NAMES[1]).unlink()
        with self.assertRaises(ValueError):check(self.root)
        for p in self.root.iterdir():p.unlink()
        with self.assertRaises(ValueError):check(self.root)
        journals(self.root);(self.root/NAMES[1]).write_bytes(b'bad')
        with self.assertRaises(sqlite3.DatabaseError):check(self.root)
    def test_unreadable_database_is_not_ignored(self):
        from unittest.mock import patch
        with patch('startup_preflight.sqlite3.connect',side_effect=sqlite3.OperationalError('permission denied')):
            with self.assertRaises(sqlite3.OperationalError):check(self.root)
    def test_deferred_dual_claim_refuses_unverified_restart(self):
        self.edit(NAMES[0], 'CREATE TABLE pending_dual_claim(run_id TEXT,claim_id TEXT,plan TEXT)')
        self.assertFalse(check(self.root)['hold'])
        self.edit(NAMES[0], 'INSERT INTO pending_dual_claim VALUES(?,?,?)', ('run_0001','a'*64,'{}'))
        with self.assertRaisesRegex(ValueError, 'unresolved dual claim'):check(self.root)
    def test_unsent_scenario_event_holds_guard(self):
        self.edit(NAMES[2],"INSERT INTO runs VALUES('x','completed','restored')")
        self.edit(NAMES[2],"INSERT INTO events VALUES('x',1)")
        self.assertTrue(check(self.root)['hold'])
    def test_unconfirmed_stage_event_and_packet_refuse_start(self):
        self.edit(NAMES[3],"INSERT INTO stage VALUES('x','completed')")
        self.edit(NAMES[3],'INSERT INTO stage_events VALUES(0)')
        with self.assertRaises(ValueError):check(self.root)
        self.edit(NAMES[3],'DELETE FROM stage_events')
        self.edit(NAMES[3],"INSERT INTO stage_packets VALUES('x','submitted')")
        with self.assertRaises(ValueError):check(self.root)
    def test_installer_bootstrap_only_empty_new_directory(self):
        from startup_preflight import initialize_new
        with tempfile.TemporaryDirectory() as tmp:
            fresh=Path(tmp);initialize_new(fresh);self.assertFalse(check(fresh)['hold'])
            with self.assertRaises(ValueError):initialize_new(fresh)
