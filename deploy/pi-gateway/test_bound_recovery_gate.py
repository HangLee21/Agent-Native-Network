import hashlib,json,os,sqlite3,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent/'local-workbench'))
from tools.mobile_gateway.control_guard import recovery_in_progress
class GateTests(unittest.TestCase):
 def test_generic_reviewed_gate_and_missing_or_tampered_fail_closed(self):
  with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,{'WORKBENCH_RECOVERY_REQUIRED':'1'},clear=True):
   state=Path(tmp);evidence=state/'evidence';evidence.mkdir();run='demo-'+'a'*32
   review_id='review-'+'b'*32;review=state/'recovery'/review_id;review.mkdir(parents=True)
   live=evidence/(run+'.phase.sqlite');db=sqlite3.connect(live);db.execute('CREATE TABLE events(value TEXT)');db.commit();db.close()
   saved=review/'journal.sqlite';saved.write_bytes(live.read_bytes())
   for n in ('status.json','snapshot.json','source.json'):(review/n).write_bytes(b'{}')
   for n in ('demo-unresolved.original','control-guard.pending.original'):(review/n).write_bytes(n.encode())
   sha=lambda b:hashlib.sha256(b).hexdigest()
   markers={'latch':sha((review/'demo-unresolved.original').read_bytes()),'guard':sha((review/'control-guard.pending.original').read_bytes())}
   inputs={n:sha((review/n).read_bytes()) for n in ('status.json','snapshot.json','source.json','journal.sqlite')}
   plan={'run':run,'state':str(state.resolve()),'marker_sha256':markers,'input_sha256':inputs}
   plan_bytes=json.dumps(plan).encode();(review/'plan.json').write_bytes(plan_bytes);plan_sha=sha(plan_bytes)
   completed={'plan_sha256':plan_sha,'historical_run_unchanged':True}
   decision={'plan_sha256':plan_sha,'accepted':'I accept unverified external and UART in-flight risk','result':'approved_marker_archive_only'}
   (review/'completed.json').write_text(json.dumps(completed));(review/'decision.json').write_text(json.dumps(decision))
   gate={'state':'released','plan_sha256':plan_sha,'review':review_id,'completion_sha256':sha((review/'completed.json').read_bytes()),
         'decision_sha256':sha((review/'decision.json').read_bytes()),'refresh':None,'refresh_sha256':None,'refresh_accept_sha256':None}
   g=state/'recovery-in-progress';g.write_text(json.dumps(gate))
   self.assertFalse(recovery_in_progress(state))
   (review/'source.json').write_text('tampered');self.assertTrue(recovery_in_progress(state))
   g.unlink();self.assertTrue(recovery_in_progress(state))
