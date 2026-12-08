"""Opt-in embedded gateway launcher; run only after external-client drain review.

`python embedded_main.py --cloud-config /absolute/config.json --workbench-root /absolute/workbench -- <original studio arguments>`
Uses the explicitly selected workbench package and its normal state.
No field deployment or implicit enablement is performed by importing this file.
"""
import argparse,json,os,sqlite3,stat,sys,threading,time
from pathlib import Path
from urllib.parse import urlsplit
from remote_worker import Worker,Cloud,credentials,demo_identity
from remote_execution import Adapters
from node_monitor import NodeMonitor
from dual_cloud import DualCloud
from stage_reserving_injector import StageReservingInjector
from embedded_cloud import compose
from cloud_startup import probe as startup_probe
from cloud_lifecycle import drive_owned
from bind_retry import bind_with_retry

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--cloud-config',type=Path,required=True)
    parser.add_argument('--workbench-root',type=Path,required=True)
    args,studio_args=parser.parse_known_args()
    if studio_args and studio_args[0]=='--':studio_args=studio_args[1:]
    if not studio_args:parser.error('original Studio arguments required')
    root=args.workbench_root
    if not root.is_absolute() or not (root/'tools/mobile_gateway/studio.py').is_file():
        raise ValueError('absolute workbench root with Studio required')
    sys.path.insert(0,str(root))
    config=json.loads(args.cloud_config.read_text(encoding='utf-8'))
    if config.get('embedded_workbench_enabled') is not True:raise ValueError('embedded workbench must be explicitly enabled')
    state=Path(config['state_dir'])
    if not state.is_absolute():raise ValueError('absolute cloud state required')
    state.mkdir(parents=True,exist_ok=True,mode=0o700);info=state.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode&0o077:raise ValueError('private state required')
    modes=config.get('capabilities')
    if not isinstance(modes,list) or len(set(modes))!=len(modes) or not set(modes)<={'lora','tailscale'}:raise ValueError('invalid capabilities')
    demo=config.get('demo_http',False)
    if type(demo) is not bool:raise ValueError('invalid demo setting')
    import fcntl
    inherited=os.environ.pop('EMBEDDED_LOCK_FD',None)
    ready_fd=os.environ.pop('EMBEDDED_READY_FD',None)
    if inherited is None or ready_fd is None:raise ValueError('supervisor lock and readiness channel required')
    if inherited is not None:
        lock=int(inherited);held=os.fstat(lock);expected=(state/'remote-control.lock').stat()
        if held.st_dev!=expected.st_dev or held.st_ino!=expected.st_ino:raise ValueError('inherited control lock mismatch')
    else:lock=os.open(str(state/'remote-control.lock'),os.O_CREAT|os.O_RDWR,0o600)
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    from tools.mobile_gateway import studio as original
    if Path(original.__file__).resolve() != (root/'tools/mobile_gateway/studio.py').resolve():
        raise ValueError('unexpected workbench Studio import')
    BaseStudio=original.Studio
    class CombinedStudio(BaseStudio):
        def __init__(self,*a,**kw):
            if kw.get('injector') is None:raise ValueError('explicit workbench injector required')
            kw['injector']=StageReservingInjector(kw['injector'])
            super().__init__(*a,**kw)
            self._cloud_dispatch=None;self._cloud_monitor=None;self._cloud_thread=None
            self._cloud_close_error=None
            self._cloud_health_lock=threading.Lock();self._cloud_stop=threading.Event()
            self._cloud_state='waiting_for_supervisor';self._cloud_last_contact=None
            self._cloud_preheld=False
            # Protect original unresolved work before opening the Studio HTTP
            # listener, including while the network or cloud probe is down.
            from startup_preflight import check as startup_check
            snapshot=startup_check(state)
            if snapshot['hold']:
                self.injector.reserve_mobility('cloud_dispatcher')
                self._cloud_preheld=True
        def _health_set(self,state,contact=False):
            with self._cloud_health_lock:
                self._cloud_state=state
                if contact:self._cloud_last_contact=time.monotonic()
        def cloud_health(self):
            with self._cloud_health_lock:
                state=self._cloud_state;last=self._cloud_last_contact
            age=None if last is None else max(0,int((time.monotonic()-last)*1000))
            if state=='online' and (age is None or age>30000):state='stale'
            return {'schema':'network.embedded_cloud.health.v1','state':state,'last_contact_age_ms':age}
        def _start_cloud_after_bind(self):
            def loop():
                self._health_set('initializing')
                try:
                    identity=demo_identity(config,state) if demo else credentials(Path(config['credentials_file']))
                    studio=self
                    class HealthCloud(Cloud):
                        def post(self,*args,**kwargs):
                            try:result=super().post(*args,**kwargs)
                            except Exception:
                                studio._health_set('unavailable');raise
                            studio._health_set('online' if studio._cloud_dispatch is not None else 'initializing',contact=True)
                            return result
                    cloud=HealthCloud(config['server_url'],identity['gateway_token'],allow_demo_http=demo)
                    enabled=config.get('two_source_once_enabled',False);four=config.get('four_flow_enabled',False)
                    resolution=config.get('single_resolution_enabled',False)
                    if type(enabled) is not bool or type(four) is not bool or type(resolution) is not bool:raise ValueError('invalid task settings')
                except Exception as exc:
                    self._health_set('failed');print('embedded cloud initialization failed: '+type(exc).__name__,flush=True);return
                # Empty modes cannot claim a command. This is a real poll and
                # does not resend any prior task; the server sees no nodes yet.
                while not self._cloud_stop.is_set():
                    try:
                        startup_probe(cloud,identity)
                        break
                    except Exception as exc:
                        self._health_set('unavailable');print('embedded cloud startup poll unavailable: '+type(exc).__name__,flush=True)
                        if self._cloud_stop.wait(10):return
                if self._cloud_stop.is_set():return
                worker=None
                try:
                    self._cloud_monitor=NodeMonitor(config);self._cloud_monitor.start()
                    worker=Worker(state,identity,modes,cloud,Adapters(config),self._cloud_monitor,run_channel=DualCloud(cloud) if enabled else None)
                    self._cloud_dispatch=compose(self,worker,cloud,state,enable_four=four,enable_single_resolution=resolution,preheld=self._cloud_preheld)
                    # A successful probe alone is not a running worker.
                    self._health_set('online')
                except Exception as exc:
                    self._health_set('failed');print('embedded cloud initialization failed: '+type(exc).__name__,flush=True)
                    if worker:worker.close()
                    if self._cloud_monitor:self._cloud_monitor.close()
                    return
                def step_error(exc):
                    self._health_set('unavailable');print('embedded cloud retry: '+type(exc).__name__,flush=True)
                try:drive_owned(self._cloud_dispatch,self._cloud_monitor,self._cloud_stop,step_error)
                except Exception as exc:
                    self._cloud_close_error=type(exc).__name__
                    self._health_set('failed');print('embedded cloud shutdown failed: '+type(exc).__name__,flush=True)
            self._cloud_thread=threading.Thread(target=loop,name='embedded-cloud',daemon=True)
            self._cloud_thread.start()
        def close(self):
            # Stop original workbench and await its actual filter restoration
            # while its event-capture hook remains installed.
            if self._cloud_dispatch is None:
                self._cloud_stop.set()
                if self._cloud_thread and self._cloud_thread.ident is not None:self._cloud_thread.join(12)
                if self._cloud_thread and self._cloud_thread.is_alive():raise RuntimeError('cloud startup did not stop')
                return super().close()
            runner=self._cloud_dispatch.stage.runner
            runner.stop()
            if hasattr(runner,'four'):runner.four.close()
            self.mobility.stop();self.mobility.close()
            self._cloud_stop.set()
            if self._cloud_thread.ident is not None:self._cloud_thread.join(35)
            if self._cloud_thread.is_alive():
                # Do not close SQLite under a live loop or pretend recovery.
                raise RuntimeError('cloud dispatcher did not stop; retain state and guard')
            super().close()
            if self._cloud_close_error:raise RuntimeError('cloud shutdown was not confirmed')
    BaseGateway=original.Gateway
    class CombinedGateway(BaseGateway):
        # SO_REUSEADDR permits this process to restart after its own closed
        # connections; an active same-address listener still cannot be shared.
        allow_reuse_address=True
        def __init__(self,address,state,static_dir):
            bind_with_retry(lambda:super(CombinedGateway,self).__init__(address,state,static_dir),address)
        def serve_forever(self,*a,**kw):
            def wait_for_supervisor():
                try:
                    if os.read(int(ready_fd),1)!=b'1':raise ValueError('supervisor readiness not confirmed')
                    self.state._start_cloud_after_bind()
                except Exception as exc:
                    self.state._health_set('failed')
                    print('embedded cloud readiness failed: '+type(exc).__name__,flush=True)
                finally:os.close(int(ready_fd))
            threading.Thread(target=wait_for_supervisor,name='cloud-readiness',daemon=True).start()
            return super().serve_forever(*a,**kw)
    original.Studio=CombinedStudio
    original.Gateway=CombinedGateway
    BaseHandler=original.StudioHandler
    class CombinedHandler(BaseHandler):
        def do_GET(self):
            if urlsplit(self.path).path=='/api/v1/embedded-cloud/health':return self.reply(200,self.server.state.cloud_health())
            return super().do_GET()
    original.StudioHandler=CombinedHandler
    sys.argv=[sys.argv[0],*studio_args]
    try:return original.main()
    finally:os.close(lock)

if __name__=='__main__':main()
