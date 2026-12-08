import unittest,tempfile,os,sys,json,io
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent/'local-workbench'))
from embedded_workbench_run import SubprocessBridge,bind_state
class Tests(unittest.TestCase):
 def test_only_exact_studio_child_is_replaced_and_arguments_preserved(self):
  bridge=SubprocessBridge(None,Path('/candidate/embedded_main.py'),Path('/state/cloud.json'),Path('/workbench'))
  orig=['python','-B','-m','tools.mobile_gateway.studio','--port','18794','--inject-config','/original/state/inject.json']
  result=bridge.translate(orig)
  self.assertEqual(result[-4:],orig[-4:]);self.assertIn('--workbench-root',result)
  other=['python','-B','-m','tools.mobile_gateway.demo_http','--execute']
  self.assertIs(bridge.translate(other),other)
 def test_only_studio_inherits_control_lock_and_readiness_pipe(self):
  class Fake:
   def Popen(self,argv,*a,**kw):self.argv,self.kw=argv,kw;return object()
  fake=Fake();bridge=SubprocessBridge(fake,Path('/candidate/main.py'),Path('/state/cloud.json'),Path('/workbench'),10,(11,12),None)
  bridge.Popen(['python','-B','-m','tools.mobile_gateway.studio'],env={'A':'B'})
  self.assertEqual(fake.kw['pass_fds'],(10,11))
  self.assertEqual(fake.kw['env']['EMBEDDED_LOCK_FD'],'10');self.assertEqual(fake.kw['env']['EMBEDDED_READY_FD'],'11')
 def test_readiness_gate_requires_all_three_expected_child_identities(self):
  import embedded_workbench_run as m
  class Child:
   def __init__(self,pid):self.pid=pid
   def poll(self):return None
  class Opener:
   def __init__(self,wrong=False):self.wrong=wrong
   def open(self,url,timeout):
    port=int(url.split(':')[2].split('/')[0]);i=port-1001
    data={'nonce':'wrong' if self.wrong and i==1 else 'n','pid':i+1,'role':['studio','demo','ui'][i]}
    return io.BytesIO(json.dumps(data).encode())
  bridge=SubprocessBridge(None,Path('/candidate/main.py'),Path('/state/cloud.json'),Path('/workbench'),10,(11,12),[('studio',1001),('demo',1002),('ui',1003)])
  bridge.children=[Child(1),Child(2),Child(3)]
  with patch.object(m.urllib.request,'build_opener',return_value=Opener()),patch.object(m.os,'write') as write:
   bridge._signal_when_ready('n');write.assert_called_once_with(12,b'1')
  with patch.object(m.urllib.request,'build_opener',return_value=Opener(True)),patch.object(m.os,'write') as write,patch.object(m.time,'monotonic',side_effect=[0,0,11]),patch.object(m.time,'sleep'):
   bridge._signal_when_ready('n');write.assert_not_called()
 def test_original_state_binding_and_pending_marker_fail_closed(self):
  with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,{},clear=True):
   root=Path(tmp);cloud=root/'cloud';state=root/'state';other=root/'other'
   for p in (cloud,state,other):p.mkdir()
   for p in (state,other):(p/'settings.json').write_text('{}');(p/'evidence').mkdir()
   with self.assertRaisesRegex(ValueError,'binding required'):bind_state(cloud,state,False)
   bind_state(cloud,state,True)
   bind_state(cloud,state,False)
   with self.assertRaisesRegex(ValueError,'identity mismatch'):bind_state(cloud,other,False)
   (state/'control-guard.pending').write_text('{}')
   with self.assertRaisesRegex(ValueError,'recovery required'):bind_state(cloud,state,False)
 def test_bound_recovery_gate_cannot_disappear(self):
  with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,{},clear=True):
   root=Path(tmp);cloud=root/'cloud';state=root/'state';cloud.mkdir();state.mkdir();(state/'evidence').mkdir()
   c=cloud.stat();s=state.stat()
   data={'cloud':str(cloud.resolve()),'cloud_device':c.st_dev,'cloud_inode':c.st_ino,'workbench':str(state.resolve()),'workbench_device':s.st_dev,'workbench_inode':s.st_ino,'recovery_required':True}
   (cloud/'embedded-state-binding.json').write_text(json.dumps(data))
   with self.assertRaisesRegex(ValueError,'gate unavailable'):bind_state(cloud,state,False)
