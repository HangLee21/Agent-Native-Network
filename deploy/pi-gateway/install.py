#!/usr/bin/env python3
"""Create a fresh installation directory and systemd user-unit templates."""
import argparse
import json
from pathlib import Path
import shutil
import sys

SOURCE = Path(__file__).resolve().parent
FILES = ('run.py', 'receive_only.py', 'topology_server.py', 'settings.example.json',
         'remote_worker.py', 'remote_execution.py', 'packet_event_evidence.py', 'scenario_journal.py', 'two_source_once.py', 'dual_cloud.py', 'node_monitor.py', 'tailnet_client.py', 'downlink_receiver.py',
         'control-settings.example.json', 'REMOTE_CONTROL.md',
         'embedded_main.py', 'embedded_cloud.py', 'embedded_workbench_run.py', 'one_owner.py',
         'stage_dispatcher.py', 'stage_reserving_injector.py', 'workbench_stage_cloud.py',
         'unified_dispatcher.py', 'four_flow_runner.py', 'multiplex_runner.py',
         'phase_reserving_client.py', 'local_workbench_bridge.py',
         'render_embedded_unit.py',
         'check_service_environment.py', 'single_resolution.py', 'startup_preflight.py', 'legacy_journal_migration.py', 'migration_guard.py', 'bootstrap_new_state.py',
         'cloud_startup.py',
         'cloud_lifecycle.py',
         'bind_retry.py',
         'tools/mobile_gateway/__init__.py', 'tools/mobile_gateway/upload.py',
         'tools/mobile_gateway/topology_upload.py', 'README.md')


def unit_quote(value):
    value = str(value)
    if any(c in value for c in '\r\n\x00'):
        raise ValueError('newline or NUL in path')
    return json.dumps(value.replace('%', '%%'), ensure_ascii=False)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--target', type=Path, required=True, help='new absolute directory')
    a = p.parse_args()
    if not a.target.is_absolute():
        p.error('target must be absolute')
    target = a.target
    # Never merge into an existing installation or replace its state/configuration.
    target.mkdir(parents=True, exist_ok=False, mode=0o700)
    for name in FILES:
        dest = target/name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(SOURCE/name, dest)
    workbench=SOURCE/'local-workbench'
    if not workbench.is_dir():raise ValueError('bundled workbench is missing')
    shutil.copytree(workbench,target/'local-workbench',ignore=shutil.ignore_patterns('__pycache__','*.pyc','state','state-binding.json'))
    state = target/'state'
    state.mkdir(mode=0o700)
    info=state.stat()
    (state/'new-installation.json').write_text(json.dumps({'state':'prepared','identity':[info.st_dev,info.st_ino]})+'\n',encoding='utf8')
    settings = json.loads((target/'settings.example.json').read_text(encoding='utf-8'))
    settings['state_dir'] = str(state)
    (target/'settings.json').write_text(json.dumps(settings, indent=2)+'\n', encoding='utf-8')
    control = json.loads((target/'control-settings.example.json').read_text(encoding='utf-8'))
    control['state_dir'] = str(state)
    control['credentials_file'] = str(Path.home()/'.config/pi-gateway/control-credentials.json')
    (target/'control-settings.json').write_text(json.dumps(control, indent=2)+'\n', encoding='utf-8')
    units = target/'systemd'
    units.mkdir()
    for component in ('receiver', 'uploader'):
        cmd = ' '.join(unit_quote(x) for x in (sys.executable, '-u', target/'run.py', component, '--config', target/'settings.json'))
        content = ('[Unit]\nDescription=Pi gateway '+component+'\nAfter=network.target\n\n'
                   '[Service]\nType=simple\nWorkingDirectory='+unit_quote(target)+'\nExecStart='+cmd+'\n'
                   'Restart=on-failure\nRestartSec=5\nNoNewPrivileges=true\n\n'
                   '[Install]\nWantedBy=default.target\n')
        (units/('pi-gateway-'+component+'.service')).write_text(content, encoding='utf-8')
    cmd = ' '.join(unit_quote(x) for x in (sys.executable, '-u', target/'remote_worker.py', '--config', target/'control-settings.json'))
    content = ('[Unit]\nDescription=Pi gateway remote control\nAfter=network.target\n\n'
               '[Service]\nType=simple\nWorkingDirectory='+unit_quote(target)+'\nExecStart='+cmd+'\n'
               'Restart=on-failure\nRestartSec=5\nNoNewPrivileges=true\n\n'
               '[Install]\nWantedBy=default.target\n')
    (units/'pi-gateway-control.service').write_text(content, encoding='utf-8')
    print('Created installation and unit templates. Edit settings.json; no service has been started.')


if __name__ == '__main__':
    main()
