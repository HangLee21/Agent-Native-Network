"""Create a new systemd user-unit file from explicitly supplied existing paths."""
import argparse,sys,json,re,posixpath
from pathlib import Path

def unit_quote(value):
    value=str(value)
    if any(c in value for c in '\r\n\x00'):raise ValueError('newline or NUL in path')
    return json.dumps(value.replace('%','%%'),ensure_ascii=False)

def unit_path(value):
    """Unquoted systemd path; reject syntax rather than guess its escaping."""
    value=str(value)
    if (not re.fullmatch(r'/[A-Za-z0-9_./ -]*',value) or
        value.rstrip()!=value or posixpath.normpath(value)!=value):
        raise ValueError('canonical absolute POSIX path with safe characters required')
    return value

def render(launcher,workbench,state,config):
    for value in (launcher,workbench,state,config):
        unit_path(value)
    args=(unit_path(sys.executable),'-B',launcher,'--workbench-root',workbench,'--workbench-state',state,'--cloud-config',config)
    return ('[Unit]\nDescription=Embedded local network workbench and cloud control\nAfter=network.target\n\n'
            '[Service]\nType=simple\nWorkingDirectory='+unit_path(workbench)+'\nExecStart='+' '.join(unit_quote(x) for x in args)+
            '\nRestart=no\n\n[Install]\nWantedBy=default.target\n')

def posix_environment_path(value):
    if not isinstance(value,str):raise ValueError('canonical absolute POSIX environment path required')
    return unit_path(value)

def render_system(launcher,workbench,state,config,service_user,python_executable,node_dir,service_home):
    for value in (launcher,workbench,state,config,python_executable):
        unit_path(value)
    if not isinstance(service_user,str) or not re.fullmatch(r'[a-z_][a-z0-9_-]{0,30}\$?',service_user):
        raise ValueError('invalid system service user')
    node_dir=posix_environment_path(node_dir);service_home=posix_environment_path(service_home)
    args=(python_executable,'-B',launcher,'--workbench-root',workbench,'--workbench-state',state,'--cloud-config',config)
    return ('[Unit]\nDescription=Embedded local network workbench and cloud control\n'
            'Wants=network-online.target\nAfter=network-online.target\nStartLimitIntervalSec=300\nStartLimitBurst=3\n\n'
            '[Service]\nType=simple\nUser='+service_user+'\nWorkingDirectory='+unit_path(workbench)+
            '\nEnvironment='+unit_quote('HOME='+service_home)+
            '\nEnvironment='+unit_quote('PATH='+node_dir+':/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin')+
            '\nExecStart='+' '.join(unit_quote(x) for x in args)+
            '\nRestart=on-failure\nRestartSec=5\nTimeoutStopSec=120\nKillMode=control-group\n\n'
            '[Install]\nWantedBy=multi-user.target\n')

def main():
    p=argparse.ArgumentParser();p.add_argument('--launcher',type=Path,required=True);p.add_argument('--workbench-root',type=Path,required=True)
    p.add_argument('--workbench-state',type=Path,required=True);p.add_argument('--cloud-config',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--scope',choices=('user','system'),default='user');p.add_argument('--service-user')
    p.add_argument('--python',type=Path,default=Path(sys.executable))
    p.add_argument('--node-dir');p.add_argument('--service-home')
    a=p.parse_args()
    if a.scope=='system':
        content=render_system(a.launcher,a.workbench_root,a.workbench_state,a.cloud_config,a.service_user,a.python,a.node_dir,a.service_home)
    else:
        if a.service_user is not None or a.node_dir is not None or a.service_home is not None:p.error('system environment options apply only to system scope')
        content=render(a.launcher,a.workbench_root,a.workbench_state,a.cloud_config)
    with a.output.open('x',encoding='utf8') as f:f.write(content)
if __name__=='__main__':main()
