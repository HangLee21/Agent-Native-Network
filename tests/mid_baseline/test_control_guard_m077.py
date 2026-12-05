import json
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.mobile_gateway.control_guard import ControlGuard
from tools.mobile_gateway.demo_http import Coordinator
from tools.mobile_gateway.inject import SerialInjector, InjectError, InjectInvalid, InjectNotConfigured, InjectCancelled
from tools.mobile_gateway.tailnet import TailnetError

A='02:00:00:00:00:01';B='02:00:00:00:00:02'
class Pi:
    def __init__(self,fail=False):self.nodes={A:'fake-a',B:'fake-b'};self.calls=[];self.fail=fail
    def call(self,mac,cmd,args,rid,timeout=None):
        self.calls.append(cmd)
        if self.fail:raise TailnetError('outcome unknown')
        return {'ok':True,'cmd':'send','origin':A,'dst':B,'origin_boot':42,'packet_seq':7}

class GuardTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.config=self.root/'inject.json'
        self.config.write_text(json.dumps({'schema':'network.inject.v2','transport':'tailscale','max_payload_bytes':124}),encoding='utf-8')
    def test_real_other_process_blocks_both_entries_then_release(self):
        code=('import sys;from tools.mobile_gateway.control_guard import ControlGuard;'
              'g=ControlGuard(sys.argv[1]);g.acquire();print("locked",flush=True);sys.stdin.readline();g.release()')
        child=subprocess.Popen([sys.executable,'-B','-c',code,str(self.root)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
        try:
            self.assertEqual(child.stdout.readline().strip(),'locked')
            pi=Pi();injector=SerialInjector(self.config,tailnet_factory=lambda _:pi)
            with self.assertRaises(InjectError):injector.send(A,B,'61','packet-test-001')
            self.assertEqual(pi.calls,[])
            c=Coordinator(self.root,lambda:pi,control_dir=self.root)
            with c.lock:
                with self.assertRaises(ValueError):c._reserve('demo-test-001')
            self.assertFalse(c.service_status()['current_service_idle'])
        finally:
            child.stdin.write('\n');child.stdin.flush();child.communicate(timeout=5)
        self.assertTrue(injector.send(A,B,'61','packet-test-002')['accepted'])
        self.assertFalse((self.root/'control-guard.pending').exists())
    def test_real_studio_send_blocks_demo_until_return(self):
        code='''import sys
from tools.mobile_gateway.inject import SerialInjector
A='02:00:00:00:00:01';B='02:00:00:00:00:02'
class Pi:
 nodes={A:'a',B:'b'}
 def call(self,mac,cmd,args,rid,timeout=None):
  print('inside_send',flush=True);sys.stdin.readline()
  return {'ok':True,'cmd':'send','origin':A,'dst':B,'origin_boot':42,'packet_seq':7}
SerialInjector(sys.argv[1],tailnet_factory=lambda _:Pi()).send(A,B,'61','packet-test-001')
'''
        child=subprocess.Popen([sys.executable,'-B','-c',code,str(self.config)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
        try:
            self.assertEqual(child.stdout.readline().strip(),'inside_send')
            c=Coordinator(self.root,lambda:None,control_dir=self.root)
            with c.lock:
                with self.assertRaises(ValueError):c._reserve('phase-test-001')
        finally:
            child.stdin.write('\n');child.stdin.flush();child.communicate(timeout=5)
        self.assertEqual(child.returncode,0)
        with c.lock:c._reserve('phase-test-002');c._settle(True)
    def test_demo_reservation_blocks_studio_and_success_releases(self):
        c=Coordinator(self.root,lambda:None,control_dir=self.root)
        with c.lock:c._reserve('phase-test-001')
        pi=Pi();injector=SerialInjector(self.config,tailnet_factory=lambda _:pi)
        with self.assertRaises(InjectError):injector.send(A,B,'61','packet-test-001')
        self.assertEqual(pi.calls,[]);self.assertTrue(injector.status()['busy'])
        with c.lock:c._settle(True)
        self.assertTrue(injector.send(A,B,'61','packet-test-002')['accepted'])
    def test_unknown_studio_send_persists_across_coordinator_restart(self):
        pi=Pi(fail=True);injector=SerialInjector(self.config,tailnet_factory=lambda _:pi)
        with self.assertRaises(InjectError):injector.send(A,B,'61','packet-test-001')
        self.assertTrue((self.root/'control-guard.pending').exists())
        c=Coordinator(self.root,lambda:pi,control_dir=self.root)
        self.assertFalse(c.service_status()['current_service_idle'])
        with c.lock:
            with self.assertRaises(ValueError):c._reserve('phase-test-001')
        self.assertEqual(pi.calls,['send_manual'])
    def test_invalid_payload_does_not_leave_marker(self):
        injector=SerialInjector(self.config,tailnet_factory=lambda _:Pi())
        with self.assertRaises(InjectInvalid):injector.send(A,B,'aa'*125,'packet-test-001')
        self.assertFalse((self.root/'control-guard.pending').exists())

    def test_missing_mapping_releases_guard_before_device_call(self):
        for missing in (A,B):
            with self.subTest(missing=missing):
                pi=Pi();del pi.nodes[missing]
                injector=SerialInjector(self.config,tailnet_factory=lambda _:pi)
                with self.assertRaises(InjectNotConfigured):injector.send(A,B,'61','packet-test-001')
                self.assertEqual(pi.calls,[])
                self.assertFalse((self.root/'control-guard.pending').exists())
                self.assertFalse(injector.status()['busy'])
                c=Coordinator(self.root,lambda:pi,control_dir=self.root)
                with c.lock:c._reserve('phase-test-001');c._settle(True)

    def test_cancelled_before_dispatch_releases_guard(self):
        pi=Pi();cancel=threading.Event();cancel.set()
        injector=SerialInjector(self.config,tailnet_factory=lambda _:pi)
        with self.assertRaises(InjectCancelled):
            injector.send(A,B,'61','packet-test-001',_cancel_event=cancel)
        self.assertEqual(pi.calls,[])
        self.assertFalse((self.root/'control-guard.pending').exists())

    def test_local_factory_failure_releases_guard(self):
        def fail(_):raise TailnetError('configuration unavailable')
        injector=SerialInjector(self.config,tailnet_factory=fail)
        with self.assertRaises(InjectError):injector.send(A,B,'61','packet-test-001')
        self.assertFalse((self.root/'control-guard.pending').exists())

    def test_missing_state_directory_is_created_and_send_excludes_demo(self):
        directory=self.root/'new-install'/'data'
        entered=threading.Event();finish=threading.Event();errors=[]
        class WaitingPi(Pi):
            def call(self,*args,**kwargs):
                entered.set()
                if not finish.wait(5):raise RuntimeError('test timed out')
                return super().call(*args,**kwargs)
        pi=WaitingPi();injector=SerialInjector(directory/'inject.json',tailnet_factory=lambda _:pi)
        injector.config=lambda: {'transport':'tailscale','max_payload_bytes':124,'tailnet_config':'unused'}
        def send():
            try:injector.send(A,B,'61','packet-test-001')
            except BaseException as exc:errors.append(exc)
        worker=threading.Thread(target=send);worker.start()
        try:
            self.assertTrue(entered.wait(5));self.assertTrue((directory/'control-guard.pending').exists())
            c=Coordinator(self.root/'demo',lambda:pi,control_dir=directory)
            with c.lock:
                with self.assertRaises(ValueError):c._reserve('phase-test-001')
        finally:
            finish.set();worker.join(5)
        self.assertFalse(worker.is_alive());self.assertEqual(errors,[])
        self.assertFalse((directory/'control-guard.pending').exists())

    def test_cannot_create_state_directory_rejects_before_send(self):
        directory=self.root/'new-install'/'data';pi=Pi()
        injector=SerialInjector(directory/'inject.json',tailnet_factory=lambda _:pi)
        injector.config=lambda: {'transport':'tailscale','max_payload_bytes':124,'tailnet_config':'unused'}
        with patch.object(Path,'mkdir',side_effect=PermissionError('denied')):
            with self.assertRaises(InjectError):injector.send(A,B,'61','packet-test-001')
        self.assertEqual(pi.calls,[])
        self.assertFalse(directory.exists())

if __name__=='__main__':unittest.main()
