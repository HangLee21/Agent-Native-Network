"""Installed service-unit verification; never installs or starts system services."""
import os,shutil,subprocess,sys,tempfile,unittest
from pathlib import Path
from install import service_unit

HERE=Path(__file__).resolve().parent
class UnitTests(unittest.TestCase):
 def test_three_units_preserve_arguments_and_space_workdir(self):
  target='/tmp/pi gateway'
  for component in ('receiver','uploader','control'):
   with self.subTest(component=component):
    value=service_unit(component,target,'/usr/bin/python3')
    self.assertIn('WorkingDirectory=/tmp/pi gateway\n',value)
    self.assertNotIn('WorkingDirectory="',value)
    self.assertIn('"/usr/bin/python3" "-u" ',value)
    self.assertIn('"/tmp/pi gateway/'+('remote_worker.py' if component=='control' else 'run.py')+'"',value)
    self.assertIn('"/tmp/pi gateway/'+('control-settings.json' if component=='control' else 'settings.json')+'"',value)
    if component!='control':self.assertIn('"'+component+'"',value)
    self.assertIn('Restart=on-failure\nRestartSec=5\nNoNewPrivileges=true\n',value)
 def test_untrusted_path_or_python_is_rejected(self):
  bad=['relative','/tmp/../evil','/tmp/new\nExecStart=/bin/false','/tmp/a%h','/tmp/a$PATH','/tmp/a;bad','/tmp/a"bad','/tmp/a\\bad','/tmp/tab\tbad','/tmp/end ']
  for value in bad:
   with self.subTest(target=value),self.assertRaises(ValueError):service_unit('receiver',value,'/usr/bin/python3')
   with self.subTest(python=value),self.assertRaises(ValueError):service_unit('uploader','/tmp/safe',value)
  with self.assertRaises(ValueError):service_unit('unexpected','/tmp/safe','/usr/bin/python3')
 @unittest.skipUnless(os.name=='posix' and shutil.which('systemd-analyze'),'Linux systemd-analyze required')
 def test_actual_installer_produces_three_systemd_verified_units(self):
  with tempfile.TemporaryDirectory(prefix='gateway unit check ') as tmp:
   root=Path(tmp);target=root/'install with space'
   subprocess.run([sys.executable,'-B',str(HERE/'install.py'),'--target',str(target)],check=True,stdout=subprocess.DEVNULL,timeout=60)
   for component in ('receiver','uploader','control'):
    with self.subTest(component=component):
     unit=target/'systemd'/('pi-gateway-'+component+'.service')
     self.assertIn('WorkingDirectory='+str(target)+'\n',unit.read_text(encoding='utf8'))
     result=subprocess.run(['systemd-analyze','verify',str(unit)],text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30)
     self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)
   evil=root/'bad%h'
   result=subprocess.run([sys.executable,'-B',str(HERE/'install.py'),'--target',str(evil)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=15)
   self.assertNotEqual(result.returncode,0);self.assertFalse(evil.exists())
