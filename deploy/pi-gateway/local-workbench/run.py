"""Start only this workbench's loopback processes; use Ctrl-C to stop."""
import json
import os
from pathlib import Path
import shutil
import secrets
import signal
import subprocess
import sys
import time
import uuid
import urllib.request
from tools.mobile_gateway.control_guard import recovery_in_progress

ROOT=Path(__file__).resolve().parent
STATE=ROOT/'state'

def main():
    if recovery_in_progress(STATE):
        raise RuntimeError('Recovery is incomplete; review its audit before starting')
    def halt(*_): raise KeyboardInterrupt()
    signal.signal(signal.SIGTERM,halt)
    if hasattr(signal,'SIGBREAK'):signal.signal(signal.SIGBREAK,halt)
    settings=json.loads((STATE/'settings.json').read_text(encoding='utf-8'))
    if set(settings)!={'ui_port','studio_port','demo_port','topology_port'} or any(type(v) is not int or not 1024<=v<=65535 for v in settings.values()):
        raise ValueError('invalid settings')
    if len(set(settings.values()))!=4:raise ValueError('ports must be distinct')
    node=shutil.which('node')
    if not node:raise RuntimeError('Node.js 22.18+ or 24.12+ is required')
    version=subprocess.check_output([node,'--version'],text=True).strip().lstrip('v').split('.')
    major,minor=int(version[0]),int(version[1])
    if not ((major==22 and minor>=18) or (major==24 and minor>=12) or major>24):
        raise RuntimeError('Node.js 22.18+ or 24.12+ is required')
    config=ROOT/'frontend/dist/network-config.json'
    data=json.loads(config.read_text(encoding='utf-8'))
    data['profiles']['gateway']['apiBaseUrl']='http://127.0.0.1:%d'%settings['studio_port']
    config.write_text(json.dumps(data,indent=2)+'\n',encoding='utf-8')
    output=STATE/('capture-'+uuid.uuid4().hex)
    args=[
      [sys.executable,'-B','-m','tools.mobile_gateway.studio','--host','127.0.0.1','--port',str(settings['studio_port']),
       '--output',str(output),'--fleet',str(STATE/'fleet.json'),'--inject-config',str(STATE/'inject.json'),
       '--packets-db',str(STATE/'packets.sqlite3'),'--replay-db',str(STATE/'replay.sqlite3'),
       '--topology-port',str(settings['topology_port']),'--gateway-mode','legacy_local'],
      [sys.executable,'-B','-m','tools.mobile_gateway.demo_http','--mapping',str(STATE/'tailnet-control.json'),
       '--evidence-dir',str(STATE/'evidence'),'--control-dir',str(STATE),'--port',str(settings['demo_port']),'--execute'],
      [node,str(ROOT/'scripts/network-studio/serve.mjs'),'--port',str(settings['ui_port'])]]
    children=[]
    env=os.environ.copy()
    for key in ('NETWORK_SERVER_URL','NETWORK_SITE_ID','NETWORK_TOKEN','NETWORK_UPLOAD_URL','NETWORK_UPLOAD_SITE_ID','NETWORK_UPLOAD_TOKEN'):
        env.pop(key,None)
    nonce=secrets.token_hex(32)
    env['LOCAL_WORKBENCH_NONCE']=nonce
    env['LOCAL_WORKBENCH_STUDIO_PORT']=str(settings['studio_port'])
    env['LOCAL_WORKBENCH_DEMO_PORT']=str(settings['demo_port'])
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    def ready(child, port, role):
        # A prior non-reuse listener can leave TIME_WAIT after clean stop.
        # The embedded Studio itself fails immediately for a live listener.
        deadline=time.monotonic()+75
        while time.monotonic()<deadline:
            for existing in children:
                if existing.poll() is not None:raise RuntimeError('workbench component failed before readiness')
            try:
                with opener.open('http://127.0.0.1:%d/__local_workbench_ready'%port,timeout=.5) as response:
                    value=json.load(response)
                if value=={'nonce':nonce,'pid':child.pid,'role':role}:return
                raise RuntimeError('port is occupied by another service')
            except (OSError,ValueError):
                time.sleep(.05)
        raise RuntimeError('workbench component did not become ready')
    try:
        for index, (role,port) in enumerate((('studio',settings['studio_port']),('demo',settings['demo_port']),('ui',settings['ui_port']))):
            child=subprocess.Popen(args[index],cwd=str(ROOT),env=env)
            children.append(child)
            ready(child,port,role)
            if role=='studio':env['LOCAL_WORKBENCH_STUDIO_PID']=str(child.pid)
            if role=='demo':env['LOCAL_WORKBENCH_DEMO_PID']=str(child.pid)
        ready(children[0],settings['studio_port'],'studio')
        ready(children[1],settings['demo_port'],'demo')
        print('Workbench: http://127.0.0.1:%d/studio.html'%settings['ui_port'],flush=True)
        print('Multi-hop: http://127.0.0.1:%d/mobility.html'%settings['ui_port'],flush=True)
        print('In the dual-source and phase panels set local service port to %d.'%settings['demo_port'],flush=True)
        while True:
            for child in children:
                if child.poll() is not None:raise RuntimeError('workbench component exited: '+str(child.returncode))
            time.sleep(.5)
    except KeyboardInterrupt:
        return 0
    finally:
        for child in children:
            if child.poll() is None: child.terminate()
        for child in children:
            child.wait()

if __name__=='__main__':
    try:raise SystemExit(main())
    except (OSError,ValueError,RuntimeError,KeyError) as exc:
        print('Workbench unavailable: '+str(exc),file=sys.stderr);raise SystemExit(2)
