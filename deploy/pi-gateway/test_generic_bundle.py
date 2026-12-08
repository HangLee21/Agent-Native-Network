import hashlib,subprocess,sys,tempfile,unittest
from pathlib import Path
HERE=Path(__file__).resolve().parent
class BundleTests(unittest.TestCase):
 def test_fresh_install_contains_workbench_runtime_dependencies(self):
  with tempfile.TemporaryDirectory() as tmp:
   target=Path(tmp)/'install'
   subprocess.run([sys.executable,'-B',str(HERE/'install.py'),'--target',str(target)],check=True,stdout=subprocess.DEVNULL)
   names=['firmware/mid_baseline/field_agent/lora_ref/decoder.py','tools/flight_link/gateway.py','tools/mobile_gateway/mobility.py','tools/mobile_gateway/phase_demo.py']
   for name in names:
    src=HERE/'local-workbench'/name;dst=target/'local-workbench'/name
    self.assertTrue(dst.is_file(),name)
    self.assertEqual(hashlib.sha256(src.read_bytes()).digest(),hashlib.sha256(dst.read_bytes()).digest())
   self.assertFalse((target/'local-workbench'/'state').exists())
   self.assertFalse((target/'local-workbench'/'state-binding.json').exists())
   self.assertTrue((target/'embedded_workbench_run.py').is_file());self.assertTrue((target/'render_embedded_unit.py').is_file())
