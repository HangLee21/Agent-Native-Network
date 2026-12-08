#!/usr/bin/env python3
"""Run one explicitly configured Pi gateway component."""
import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('component', choices=('receiver', 'uploader'))
    p.add_argument('--config', required=True, type=Path)
    a = p.parse_args()
    try:
        config = json.loads(a.config.read_text(encoding='utf-8'))
        udp, http, interval = (config[k] for k in ('udp_port', 'http_port', 'interval_s'))
        if any(type(v) is not int or not 1024 <= v <= 65535 for v in (udp, http)):
            raise ValueError('invalid port')
        if type(interval) is not int or not 2 <= interval <= 300:
            raise ValueError('invalid interval')
        if a.component == 'receiver':
            os.execv(sys.executable, [sys.executable, '-u', str(ROOT/'receive_only.py'),
                                      '--udp-port', str(udp), '--http-port', str(http)])
        server, site = config['server_url'], config['site_id']
        if not isinstance(server, str) or not isinstance(site, str) or not server or not site:
            raise ValueError('server_url and site_id required')
        from tools.mobile_gateway.upload import _configuration
        env = os.environ.copy()
        env.update(NETWORK_SERVER_URL=server, NETWORK_SITE_ID=site)
        demo = config.get('demo_http', False)
        if type(demo) is not bool:
            raise ValueError('demo_http must be boolean')
        if demo:
            env['NETWORK_TOKEN'] = ''
        valid, reason = _configuration(env, allow_demo_http=demo)
        if not valid:
            raise ValueError(reason)
        state_dir = Path(config['state_dir'])
        if not state_dir.is_absolute():
            raise ValueError('state_dir must be absolute')
        state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Lock remains held across exec; a second configured uploader fails closed.
        import fcntl
        lock = os.open(str(state_dir/'publisher.lock'), os.O_CREAT | os.O_RDWR, 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        os.set_inheritable(lock, True)
        env['PYTHONPATH'] = str(ROOT)
        os.chdir(ROOT)
        args = [sys.executable, '-u', '-m', 'tools.mobile_gateway.topology_upload',
                  '--source', 'http://127.0.0.1:%d/api/v1/lora/topology' % http,
                  '--state', str(state_dir/'topology-publisher.sqlite'), '--interval', str(interval)]
        if demo:
            args.append('--demo-http')
        os.execve(sys.executable, args, env)
    except (ValueError, OSError, KeyError, TypeError, ImportError) as exc:
        print('pi-gateway configuration or startup failed: %s' % type(exc).__name__, file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
