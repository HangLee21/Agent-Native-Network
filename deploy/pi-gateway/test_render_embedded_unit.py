import unittest
from pathlib import Path
from render_embedded_unit import render,render_system
class Tests(unittest.TestCase):
 def test_unit_requires_explicit_paths_and_never_enables_initial_binding(self):
  import os
  p=Path(os.path.abspath('target root'))
  unit=render(p/'embedded_workbench_run.py',p/'local-workbench',p/'original state',p/'cloud.json')
  self.assertIn('embedded_workbench_run.py',unit);self.assertIn('original state',unit)
  self.assertNotIn('--bind-existing-state',unit);self.assertIn('Restart=no',unit)
  with self.assertRaises(ValueError):render(Path('relative'),p,p,p)
 def test_system_unit_runs_as_selected_user_with_bounded_restart(self):
  import os
  p=Path(os.path.abspath('target root'))
  unit=render_system(p/'embedded_workbench_run.py',p/'local-workbench',p/'old-state',p/'cloud.json','eora',p/'python3','/home/eora/node/bin','/home/eora')
  for value in ('User=eora','WantedBy=multi-user.target','After=network-online.target','Restart=on-failure',
                'StartLimitIntervalSec=300','StartLimitBurst=3','TimeoutStopSec=120','KillMode=control-group'):
   self.assertIn(value,unit)
  self.assertIn('Environment="HOME=/home/eora"',unit)
  self.assertIn('Environment="PATH=/home/eora/node/bin:/usr/local/sbin:',unit)
  self.assertNotIn('--bind-existing-state',unit)
  self.assertNotIn('token',unit.lower())
  for invalid in ('root\nExecStart=/bin/sh','', 'eora user',None):
   with self.subTest(invalid=invalid),self.assertRaises(ValueError):render_system(p/'launcher',p,p,p,invalid,p/'python','/home/eora/node/bin','/home/eora')
  for invalid in ('relative','/node:evil','/node/../evil','/node%N','/node\nother'):
   with self.subTest(invalid=invalid),self.assertRaises(ValueError):render_system(p/'launcher',p,p,p,'eora',p/'python',invalid,'/home/eora')
