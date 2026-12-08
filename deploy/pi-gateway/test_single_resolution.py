import json,sqlite3,unittest
from single_resolution import SingleResolution

IDENTITY={'site_id':'test_site','gateway_id':'test_gateway'}
CLAIM='a'*64
class Cloud:
    def __init__(self):self.calls=[];self.replies={}
    def post(self,path,body):
        self.calls.append((path,body));return self.replies[body['command']['request_id']]
class Tests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:',isolation_level=None)
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE work(request_id TEXT PRIMARY KEY,claim_id TEXT,command TEXT,stage TEXT,report TEXT)')
        self.cloud=Cloud();self.r=SingleResolution(self.db,IDENTITY,self.cloud)
        for rid in ('req1','req2'):
            cmd={**IDENTITY,'request_id':rid,'transport':'tailscale','src':'a','dst':'b','payload_hex':'6869'}
            report={**IDENTITY,'claim_id':CLAIM,'state':'unknown','detail':'uncertain'}
            self.db.execute('INSERT INTO work VALUES(?,?,?,?,?)',(rid,CLAIM,json.dumps(cmd),'done',json.dumps(report)))
            self.cloud.replies[rid]={'request_id':rid,'resolved':True,'state':'resolved_unknown','evidence_ref':'audit-1','resolved_at_ms':1}
    def test_two_and_restart_preserve_unknown(self):
        self.assertTrue(self.r.outstanding());self.assertTrue(self.r.reconcile());self.assertFalse(self.r.outstanding())
        self.assertEqual(len(self.cloud.calls),2)
        self.assertTrue(all(json.loads(x[0])['state']=='unknown' for x in self.db.execute('SELECT report FROM work')))
        again=SingleResolution(self.db,IDENTITY,None);self.assertFalse(again.outstanding());self.assertTrue(again.reconcile())
    def test_failure_blocks_then_resumes(self):
        self.cloud.replies['req2']['resolved']=False
        self.assertFalse(self.r.reconcile());self.assertTrue(self.r.outstanding())
        self.cloud.replies['req2']['resolved']=True
        self.assertTrue(self.r.reconcile());self.assertEqual(len(self.cloud.calls),3)
    def test_wrong_claim_fails_closed(self):
        self.db.execute("UPDATE work SET claim_id=? WHERE request_id='req1'",('b'*64,))
        self.assertFalse(self.r.reconcile());self.assertEqual(len(self.cloud.calls),0)
    def test_changed_payload_invalidates_audit(self):
        self.assertTrue(self.r.reconcile())
        self.db.execute("UPDATE work SET command=replace(command,'6869','6868') WHERE request_id='req1'")
        self.assertTrue(self.r.outstanding());self.assertFalse(self.r.reconcile())
    def test_wrong_request_response(self):
        self.cloud.replies['req1']['request_id']='other';self.assertFalse(self.r.reconcile())
    def test_unavailable_server(self):
        class Bad:
            def post(self,*a):raise OSError()
        self.assertFalse(SingleResolution(self.db,IDENTITY,Bad()).reconcile())
    def test_readonly_preview_does_not_create_missing_database(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from single_resolution import preview
        with TemporaryDirectory() as t:
            path=Path(t)/'missing.sqlite'
            with self.assertRaises(FileNotFoundError):preview(path)
            self.assertFalse(path.exists())
