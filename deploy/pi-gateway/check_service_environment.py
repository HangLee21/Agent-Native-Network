"""Read-only local check; does not contact SSH hosts or read key contents."""
import os, shutil, subprocess
from render_embedded_unit import posix_environment_path

def check(user, home, node_dir):
    import pwd
    home=posix_environment_path(home); node_dir=posix_environment_path(node_dir)
    account=pwd.getpwnam(user)
    node=shutil.which('node'); ssh=shutil.which('ssh')
    if not (account.pw_uid==os.getuid() and account.pw_dir==home and os.environ.get('HOME')==home
            and os.environ.get('PATH','').split(':')[0]==node_dir and node==node_dir+'/node' and ssh):
        raise ValueError('service identity or executable environment mismatch')
    for command in ([node,'--version'],[ssh,'-V']):
        subprocess.run(command,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10)
    return {'identity_matches':True,'home_matches':True,'node_runs':True,'ssh_runs':True,
            'ssh_directory_readable':os.access(home+'/.ssh',os.R_OK|os.X_OK),
            'known_hosts_readable':os.access(home+'/.ssh/known_hosts',os.R_OK)}

if __name__=='__main__':
    import argparse,json
    p=argparse.ArgumentParser();p.add_argument('--user',required=True);p.add_argument('--home',required=True);p.add_argument('--node-dir',required=True)
    a=p.parse_args();print(json.dumps(check(a.user,a.home,a.node_dir),sort_keys=True))
