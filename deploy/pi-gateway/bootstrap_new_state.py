"""Initialize only the installer's explicitly new, never-used state."""
import argparse,json,os
from pathlib import Path
from remote_worker import demo_identity,credentials
from startup_preflight import initialize_new,NAMES
from migration_guard import sync_state

def bootstrap(config):
    state=Path(config['state_dir'])
    if not state.is_absolute() or state.is_symlink() or not state.is_dir():raise ValueError('invalid new state')
    info=state.stat();marker=state/'new-installation.json'
    if marker.is_symlink() or json.loads(marker.read_text(encoding='utf8'))!={'state':'prepared','identity':[info.st_dev,info.st_ino]}:
        raise ValueError('new installation marker missing or invalid')
    if any(p.name!='new-installation.json' for p in state.iterdir()):raise ValueError('new state is not empty')
    demo=config.get('demo_http',False)
    if type(demo) is not bool:raise ValueError('invalid demo setting')
    if demo:demo_identity(config,state)
    else:credentials(Path(config['credentials_file']))
    initialize_new(state,allowed_files={'new-installation.json','demo-gateway-id','demo-identity.json'})
    sync_state(state,NAMES)
    tmp=state/'new-installation.pending'
    fd=os.open(str(tmp),os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'w',encoding='utf8') as f:
        json.dump({'state':'complete','identity':[info.st_dev,info.st_ino]},f);f.flush();os.fsync(f.fileno())
    os.replace(tmp,marker)
    sync_state(state,NAMES)

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--cloud-config',required=True,type=Path);a=p.parse_args()
    bootstrap(json.loads(a.cloud_config.read_text(encoding='utf8')))
