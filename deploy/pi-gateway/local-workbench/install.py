"""Install this local workbench into a fresh private directory."""
import argparse
import json
import os
from pathlib import Path
import shutil

SOURCE=Path(__file__).resolve().parent

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--target',type=Path,required=True)
    args=p.parse_args();target=args.target
    if not target.is_absolute():p.error('target must be absolute')
    target=target.resolve()
    if target==SOURCE or SOURCE in target.parents or target in SOURCE.parents:p.error('target must be separate from source')
    target.mkdir(parents=True,exist_ok=False,mode=0o700)
    try:
        for name in ('tools','firmware','scripts','frontend'):
            shutil.copytree(SOURCE/name,target/name,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
        shutil.copyfile(SOURCE/'run.py',target/'run.py')
        shutil.copyfile(SOURCE/'README.md',target/'README.md')
        state=target/'state';state.mkdir(mode=0o700)
        (state/'evidence').mkdir(mode=0o700)
        (state/'fleet.json').write_text('{"schema_version":1,"nodes":[]}\n',encoding='utf-8')
        (state/'tailnet-control.json').write_text('{"schema":"network.tailnet.v1","nodes":{}}\n',encoding='utf-8')
        inject={'schema':'network.inject.v2','transport':'tailscale','tailnet_config':str(state/'tailnet-control.json'),
                'max_payload_bytes':124,'ports':{}}
        (state/'inject.json').write_text(json.dumps(inject,indent=2)+'\n',encoding='utf-8')
        settings={'ui_port':18518,'studio_port':18794,'demo_port':18681,'topology_port':8780}
        (state/'settings.json').write_text(json.dumps(settings,indent=2)+'\n',encoding='utf-8')
        for f in state.glob('*.json'):
            try: os.chmod(f,0o600)
            except OSError: pass
        print('Installed. Configure the private node mapping before controlling devices.')
    except Exception:
        print('Installation incomplete; retain the new directory for inspection.')
        raise

if __name__=='__main__':main()
