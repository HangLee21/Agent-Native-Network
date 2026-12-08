import os,sys,types,unittest
from unittest.mock import patch
from check_service_environment import check

class Tests(unittest.TestCase):
    def test_user_home_node_and_ssh_are_checked_without_connecting(self):
        account=types.SimpleNamespace(pw_uid=123,pw_dir='/home/service')
        pwd=types.SimpleNamespace(getpwnam=lambda user:account)
        env={'HOME':'/home/service','PATH':'/opt/node/bin:/usr/bin'}
        def which(name):return {'node':'/opt/node/bin/node','ssh':'/usr/bin/ssh'}[name]
        with patch.dict(sys.modules,{'pwd':pwd}), patch.dict(os.environ,env,clear=True), patch('os.getuid',return_value=123,create=True), patch('shutil.which',side_effect=which), patch('subprocess.run') as run:
            self.assertTrue(check('service','/home/service','/opt/node/bin')['ssh_runs'])
            self.assertEqual([x.args[0] for x in run.call_args_list],[['/opt/node/bin/node','--version'],['/usr/bin/ssh','-V']])
            os.environ['HOME']='/wrong'
            with self.assertRaises(ValueError):check('service','/home/service','/opt/node/bin')
            self.assertEqual(run.call_count,2)
