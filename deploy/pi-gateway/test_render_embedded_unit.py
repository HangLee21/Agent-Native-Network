import os,shutil,subprocess,sys,tempfile,unittest
from pathlib import Path,PurePosixPath
from unittest.mock import patch
from render_embedded_unit import render,render_system

class Tests(unittest.TestCase):
 def test_unit_requires_explicit_paths_and_never_enables_initial_binding(self):
  p=PurePosixPath('/tmp/target root')
  with patch.object(sys,'executable','/usr/bin/python3'):
   unit=render(p/'embedded_workbench_run.py',p/'local-workbench',p/'original state',p/'cloud.json')
   self.assertIn('WorkingDirectory=/tmp/target root/local-workbench\n',unit)
   self.assertIn('"/tmp/target root/embedded_workbench_run.py"',unit)
   self.assertNotIn('--bind-existing-state',unit);self.assertIn('Restart=no',unit)
   with self.assertRaises(ValueError):render(PurePosixPath('relative'),p,p,p)
 def test_system_unit_runs_as_selected_user_with_bounded_restart(self):
  p=PurePosixPath('/tmp/target root')
  unit=render_system(p/'embedded_workbench_run.py',p/'local-workbench',p/'old-state',p/'cloud.json','eora',PurePosixPath('/usr/bin/python3'),'/home/eora/node/bin','/home/eora')
  for value in ('User=eora','WantedBy=multi-user.target','After=network-online.target','Restart=on-failure',
                'StartLimitIntervalSec=300','StartLimitBurst=3','TimeoutStopSec=120','KillMode=control-group'):
   self.assertIn(value,unit)
  self.assertIn('WorkingDirectory=/tmp/target root/local-workbench\n',unit)
  self.assertNotIn('WorkingDirectory="',unit)
  self.assertIn('Environment="HOME=/home/eora"',unit)
  self.assertIn('Environment="PATH=/home/eora/node/bin:/usr/local/sbin:',unit)
  self.assertNotIn('--bind-existing-state',unit);self.assertNotIn('token',unit.lower())
  for invalid in ('root\nExecStart=/bin/sh','', 'eora user',None):
   with self.subTest(invalid=invalid),self.assertRaises(ValueError):render_system(p/'launcher',p,p,p,invalid,PurePosixPath('/usr/bin/python3'),'/home/eora/node/bin','/home/eora')
  for invalid in ('relative','/node:evil','/node/../evil','/node%N','/node\nother','/node;evil','/node"evil','/node\\evil','/node$evil','/node `evil','/node\tbad','/node trailing '):
   with self.subTest(invalid=invalid),self.assertRaises(ValueError):render_system(p/'launcher',p,p,p,'eora',PurePosixPath('/usr/bin/python3'),invalid,'/home/eora')
   with self.subTest(path=invalid),self.assertRaises(ValueError):render_system(p/'launcher',PurePosixPath(invalid),p,p,'eora',PurePosixPath('/usr/bin/python3'),'/node','/home/eora')
   for index in range(4):
    args=[p/'launcher',p,p,p];args[index]=PurePosixPath(invalid)
    with self.subTest(invalid=invalid,argument=index),self.assertRaises(ValueError):render_system(*args,'eora',PurePosixPath('/usr/bin/python3'),'/node','/home/eora')

 @unittest.skipUnless(os.name=='posix' and shutil.which('systemd-analyze'),'Linux systemd-analyze required')
 def test_real_systemd_analyze_accepts_space_paths(self):
  with tempfile.TemporaryDirectory(prefix='unit safe path ') as tmp:
   root=Path(tmp);work=root/'work bench';work.mkdir()
   content=render_system(root/'launcher.py',work,root/'old state',root/'cloud config.json','eora',Path('/bin/true'),'/usr/bin','/tmp')
   unit=root/'test-generated.service';unit.write_text(content,encoding='utf8')
   result=subprocess.run(['systemd-analyze','verify',str(unit)],text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30)
   self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)
