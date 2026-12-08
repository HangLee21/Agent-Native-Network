"""Run the original supervisor with its Studio embedded cloud worker.

This opt-in wrapper preserves original state binding and child identity checks.
It does not drain old clients or alter the original supervisor.
"""
import argparse,importlib.util,subprocess,sys,os,json,stat,threading,time,urllib.request
from pathlib import Path

class SubprocessBridge:
    def __init__(self,original,embedded,cloud_config,root,remote_lock=None,ready_pipe=None,ports=None):
        self.original,self.embedded,self.cloud_config,self.root,self.remote_lock=original,embedded,cloud_config,root,remote_lock
        self.ready_pipe,self.ports,self.children=ready_pipe,ports,[]
    def __getattr__(self,name):return getattr(self.original,name)
    def translate(self,argv):
        if isinstance(argv,list) and len(argv)>=4 and argv[1:4]==['-B','-m','tools.mobile_gateway.studio']:
            return [argv[0],'-B',str(self.embedded),'--cloud-config',str(self.cloud_config),'--workbench-root',str(self.root),'--',*argv[4:]]
        return argv
    def Popen(self,argv,*args,**kwargs):
        translated=self.translate(argv)
        if translated is not argv and self.remote_lock is not None:
            env=dict(kwargs.get('env') or os.environ);env['EMBEDDED_LOCK_FD']=str(self.remote_lock);kwargs['env']=env
            kwargs['pass_fds']=tuple(kwargs.get('pass_fds',()))+(self.remote_lock,)
            if self.ready_pipe is not None:
                env['EMBEDDED_READY_FD']=str(self.ready_pipe[0]);kwargs['pass_fds']+=(self.ready_pipe[0],)
        child=self.original.Popen(translated,*args,**kwargs)
        if self.ready_pipe is not None:
            self.children.append(child)
            if len(self.children)==3:
                nonce=kwargs.get('env',{}).get('LOCAL_WORKBENCH_NONCE')
                threading.Thread(target=self._signal_when_ready,args=(nonce,),daemon=True).start()
        return child

    def _signal_when_ready(self,nonce):
        if not nonce or not self.ports:return
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}));end=time.monotonic()+10
        while time.monotonic()<end:
            if any(c.poll() is not None for c in self.children):return
            try:
                for child,(role,port) in zip(self.children,self.ports):
                    with opener.open('http://127.0.0.1:%d/__local_workbench_ready'%port,timeout=.5) as response:value=json.load(response)
                    if value!={'nonce':nonce,'pid':child.pid,'role':role}:raise ValueError('readiness identity mismatch')
                os.write(self.ready_pipe[1],b'1');return
            except (OSError,ValueError):time.sleep(.05)

def main():
    p=argparse.ArgumentParser();p.add_argument('--workbench-root',type=Path,required=True);p.add_argument('--cloud-config',type=Path,required=True)
    p.add_argument('--workbench-state',type=Path,required=True)
    p.add_argument('--bind-existing-state',action='store_true',help='initial audited binding only')
    p.add_argument('--bind-only',action='store_true',help='bind without starting any workbench child')
    args=p.parse_args();root=args.workbench_root
    if not root.is_absolute() or not (root/'run.py').is_file() or not args.cloud_config.is_absolute() or not args.workbench_state.is_absolute():raise ValueError('absolute workbench, state and cloud config required')
    sys.path.insert(0,str(root))
    spec=importlib.util.spec_from_file_location('_original_workbench_supervisor',root/'run.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    if not hasattr(module,'STATE'):raise ValueError('generic supervisor required; incident-specific supervisor not supported')
    config=json.loads(args.cloud_config.read_text(encoding='utf8'))
    cloud=Path(config['state_dir']);state=args.workbench_state
    if not cloud.is_absolute() or not cloud.is_dir() or not state.is_dir() or not (state/'settings.json').is_file() or not (state/'evidence').is_dir():
        raise ValueError('existing original cloud and workbench states required')
    if cloud.is_symlink() or state.is_symlink():raise ValueError('state symlink forbidden')
    cinfo=cloud.stat()
    if cinfo.st_uid!=os.getuid() or cinfo.st_mode&0o077:raise ValueError('private cloud state required')
    import fcntl
    fd=os.open(str(cloud/'embedded-supervisor.lock'),os.O_CREAT|os.O_RDWR,0o600)
    remote_fd=None;ready_pipe=None
    try:
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        remote_fd=os.open(str(cloud/'remote-control.lock'),os.O_CREAT|os.O_RDWR,0o600)
        fcntl.flock(remote_fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        bind_state(cloud,state,args.bind_existing_state)
        if args.bind_only:return
        module.STATE=state.resolve()
        settings=json.loads((state/'settings.json').read_text(encoding='utf8'))
        ports=[(role,settings[key]) for role,key in (('studio','studio_port'),('demo','demo_port'),('ui','ui_port'))]
        ready_pipe=os.pipe()
        module.subprocess=SubprocessBridge(subprocess,Path(__file__).resolve().parent/'embedded_main.py',args.cloud_config,root,remote_fd,ready_pipe,ports)
        return module.main()
    finally:
        if ready_pipe is not None:
            os.close(ready_pipe[0]);os.close(ready_pipe[1])
        if remote_fd is not None:os.close(remote_fd)
        os.close(fd)

def bind_state(cloud,state,allow_initial):
    """Bind the two *existing* state roots without clearing any old records."""
    from tools.mobile_gateway.control_guard import recovery_in_progress
    cloud=cloud.resolve();state=state.resolve();c=cloud.stat();s=state.stat()
    binding=cloud/'embedded-state-binding.json';gate=state/'recovery-in-progress'
    def present(path):
        try:path.lstat();return True
        except FileNotFoundError:return False
        except OSError:return True
    if present(state/'control-guard.pending') or present(state/'evidence'/'.demo-unresolved'):
        raise ValueError('original workbench busy or recovery required')
    if recovery_in_progress(state):raise ValueError('original workbench recovery incomplete')
    expected={'cloud':str(cloud),'cloud_device':c.st_dev,'cloud_inode':c.st_ino,'workbench':str(state),
              'workbench_device':s.st_dev,'workbench_inode':s.st_ino}
    if binding.exists():
        if binding.is_symlink():raise ValueError('binding symlink forbidden')
        info=binding.stat()
        if hasattr(os,'getuid') and (info.st_uid!=os.getuid() or info.st_mode&0o077):raise ValueError('binding must be private')
        data=json.loads(binding.read_text(encoding='utf8'))
        if not isinstance(data,dict) or {k:data.get(k) for k in expected}!=expected or type(data.get('recovery_required')) is not bool:
            raise ValueError('bound state identity mismatch')
        if gate.exists() and not data['recovery_required']:
            if not allow_initial:raise ValueError('audited recovery binding update required')
            data={**data,'recovery_required':True}
            temp=cloud/'embedded-state-binding.pending'
            fd=os.open(str(temp),os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
            with os.fdopen(fd,'w',encoding='utf8') as f:
                json.dump(data,f,sort_keys=True);f.flush();os.fsync(f.fileno())
            os.replace(temp,binding)
            if os.name=='posix':
                directory=os.open(str(cloud),os.O_RDONLY)
                try:os.fsync(directory)
                finally:os.close(directory)
    else:
        if not allow_initial:raise ValueError('audited initial state binding required')
        data={**expected,'recovery_required':gate.exists()}
        fd=os.open(str(binding),os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,'w',encoding='utf8') as f:
            json.dump(data,f,sort_keys=True);f.flush();os.fsync(f.fileno())
        if os.name=='posix':
            directory=os.open(str(cloud),os.O_RDONLY)
            try:os.fsync(directory)
            finally:os.close(directory)
    if data['recovery_required']:
        os.environ['WORKBENCH_RECOVERY_REQUIRED']='1'
        if recovery_in_progress(state):raise ValueError('bound recovery gate unavailable')
if __name__=='__main__':main()
