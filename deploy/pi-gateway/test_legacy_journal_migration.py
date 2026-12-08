import os,tempfile,unittest,json,hashlib,sqlite3
from pathlib import Path
from remote_worker import Worker
from startup_preflight import check,NAMES
from legacy_journal_migration import inventory,apply

class Tests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.state=Path(self.temp.name)
        worker=Worker(self.state,{'site_id':'test','gateway_id':'test'},[],None,None,None);worker.close()
        (self.state/'remote-control.lock').touch()
    def test_preview_is_read_only_and_requires_original_ledgers(self):
        first=inventory(self.state);self.assertEqual(first['missing_optional'],[NAMES[3]])
        self.assertEqual(first,inventory(self.state));self.assertFalse((self.state/'legacy-journal-migration.json').exists())
    @unittest.skipUnless(os.name=='posix','POSIX flock required')
    def test_migrate_only_missing_optional_and_preserve_original(self):
        before=inventory(self.state)
        with self.assertRaises(ValueError):apply(self.state,'wrong','audit-ref')
        self.assertFalse((self.state/'legacy-journal-migration.json').exists())
        result=apply(self.state,before['inventory_sha256'],'audit-ref')
        self.assertEqual(result['created_optional'],[NAMES[3]]);after=inventory(self.state)
        self.assertEqual(before['files_sha256'][NAMES[1]],after['files_sha256'][NAMES[1]])
        self.assertFalse(check(self.state)['hold'])
        self.assertTrue(apply(self.state,before['inventory_sha256'],'audit-ref')['already_completed'])

class OldSingleWorkerShape(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.state=Path(self.temp.name)
        claims=sqlite3.connect(str(self.state/NAMES[0]));claims.execute('CREATE TABLE work(request_id TEXT PRIMARY KEY,claim_id TEXT,command TEXT,stage TEXT,result TEXT,report TEXT)')
        claims.execute('CREATE TABLE rx_journal_evidence(request_id TEXT PRIMARY KEY,evidence TEXT NOT NULL)')
        claims.execute('INSERT INTO rx_journal_evidence VALUES (?,?)',('old1','{}'))
        execution=sqlite3.connect(str(self.state/NAMES[1]));execution.execute('CREATE TABLE remote_execution(request_id TEXT PRIMARY KEY,digest TEXT,status TEXT,result TEXT)')
        self.original=[]
        for i in range(1,4):
            rid='old'+str(i);claim=str(i)*64
            cmd={'request_id':rid,'site_id':'site','gateway_id':'gateway','transport':'tailscale','src':'02:00:00:00:00:01','dst':'02:00:00:00:00:02','payload_hex':'01'}
            report={'site_id':'site','gateway_id':'gateway','claim_id':claim,'state':'received' if i==1 else 'unknown','detail':'fixture','source':None,'receipt':None}
            raw=json.dumps(cmd);rep=json.dumps(report);result=json.dumps({'status':'source_accepted'})
            digest=hashlib.sha256(json.dumps(cmd,sort_keys=True,separators=(',',':'),ensure_ascii=True).encode()).hexdigest()
            claims.execute('INSERT INTO work VALUES(?,?,?,?,?,?)',(rid,claim,raw,'done',result,rep));execution.execute('INSERT INTO remote_execution VALUES(?,?,?,?)',(rid,digest,'source_accepted',result))
            self.original.append((rid,result,rep))
        claims.commit();claims.close();execution.commit();execution.close()
        for name in NAMES[:2]:os.chmod(self.state/name,0o644)
        (self.state/'remote-control.lock').touch()
    def test_old_shape_preview_preserves_644_and_both_missing(self):
        value=inventory(self.state);self.assertEqual(value['missing_optional'],list(NAMES[2:]))
        if os.name=='posix':self.assertEqual((self.state/NAMES[0]).stat().st_mode&0o777,0o644)
        db=sqlite3.connect(str(self.state/NAMES[0]));self.addCleanup(db.close)
        self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='single_resolution_audit'").fetchone())
    @unittest.skipUnless(os.name=='posix','POSIX flock required')
    def test_old_shape_migrate_then_add_audit_table_without_rewriting_reports(self):
        before=inventory(self.state);apply(self.state,before['inventory_sha256'],'synthetic-reviewed')
        self.assertTrue(check(self.state)['hold'])
        from single_resolution import SingleResolution
        db=sqlite3.connect(str(self.state/NAMES[0]),isolation_level=None)
        try:
            SingleResolution(db,{'site_id':'site','gateway_id':'gateway'},None)
            self.assertEqual(db.execute('SELECT request_id,result,report FROM work ORDER BY request_id').fetchall(),self.original)
            self.assertEqual(db.execute('SELECT count(*) FROM rx_journal_evidence').fetchone()[0],1)
        finally:db.close()
