import json,os,tempfile,unittest
from pathlib import Path
from bootstrap_new_state import bootstrap
from startup_preflight import check,NAMES

class Tests(unittest.TestCase):
 @unittest.skipUnless(os.name=='posix','POSIX identity and private permissions required')
 def test_demo_identity_precedes_claims_and_new_install_only(self):
  with tempfile.TemporaryDirectory() as tmp:
   state=Path(tmp);info=state.stat()
   (state/'new-installation.json').write_text(json.dumps({'state':'prepared','identity':[info.st_dev,info.st_ino]}))
   with self.assertRaises(ValueError):check(state)
   config={'state_dir':str(state),'demo_http':True,'site_id':'test_site','gateway_id':'test_gateway'}
   bootstrap(config)
   self.assertTrue((state/'demo-identity.json').is_file());self.assertTrue(all((state/n).is_file() for n in NAMES))
   self.assertFalse(check(state)['hold'])
   with self.assertRaises(ValueError):bootstrap(config)
