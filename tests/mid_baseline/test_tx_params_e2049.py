"""E2-049 isolated startup-to-UDP TX parameters and ACK evidence."""
import base64
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from firmware.mid_baseline.field_agent.lora_ref.decoder import encode_frame
from tools.mid_baseline.gateway_probe import topology_server as mod

EUI=bytes.fromhex('b827ebfffe32e2c1')
A='02:00:00:00:00:02'; B='02:00:00:00:00:03'

class StartupTxTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='E2049-'); self.addCleanup(self.tmp.cleanup)
        self.opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.proc=None
        self.addCleanup(self.stop)
    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try: self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired: self.proc.kill(); self.proc.wait(timeout=5)
    def start(self, config=None, env_config=None):
        s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM); s.bind(('127.0.0.1',0)); self.udp=s.getsockname()[1]; s.close()
        s=socket.socket(); s.bind(('127.0.0.1',0)); self.http=s.getsockname()[1]; s.close()
        env=dict(os.environ); env.pop('LORA_TX_CONFIG',None)
        if env_config is not None:
            envpath=Path(self.tmp.name)/'env-tx.json'; envpath.write_text(json.dumps(env_config),encoding='utf-8'); env['LORA_TX_CONFIG']=str(envpath)
        args=[sys.executable,'-X','utf8','-B','-m','tools.mid_baseline.gateway_probe.topology_server','--udp-port',str(self.udp),'--port',str(self.http)]
        if config is not None:
            path=Path(self.tmp.name)/'tx.json'; path.write_text(json.dumps(config),encoding='utf-8'); args += ['--tx-config',str(path)]
        self.proc=subprocess.Popen(args,cwd=ROOT,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        until=time.monotonic()+5
        while time.monotonic()<until:
            try:
                result=self.get('topology')
                if result['receiver']['worker_state']=='running': return result
            except (OSError,ValueError,KeyError): pass
            if self.proc.poll() is not None: self.fail('isolated service exited')
            time.sleep(.03)
        self.fail('isolated service did not start')
    def get(self,path):
        with self.opener.open('http://127.0.0.1:%d/api/v1/lora/%s'%(self.http,path),timeout=1) as r: return json.load(r)
    def post(self,extra=None):
        body={'target':A,'operation':'send','dst':B,'payload_hex':'0102','ttl_ms':10000}
        if extra is not None: body['tx_config']=extra
        req=urllib.request.Request('http://127.0.0.1:%d/api/v1/lora/command'%self.http,data=json.dumps(body).encode(),headers={'Content-Type':'application/json'})
        try: r=self.opener.open(req,timeout=2)
        except urllib.error.HTTPError as exc: r=exc
        with r: return r.status,json.load(r)
    def wait(self,pred):
        until=time.monotonic()+3
        while time.monotonic()<until:
            value=self.get('commands')['commands']
            if pred(value): return value
            time.sleep(.02)
        self.fail('command state timeout')
    def exercise(self, config=None, env_config=None, expected=None):
        state=self.start(config,env_config)
        self.assertEqual(state['receiver']['downlink_tx_config'],expected)
        self.assertEqual(state['receiver']['downlink_tx_config_source'],'configured' if config is not None or env_config is not None else 'legacy_default')
        up=socket.socket(socket.AF_INET,socket.SOCK_DGRAM); down=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
        for s in (up,down): s.bind(('127.0.0.1',0)); s.settimeout(2)
        try:
            report=dict(observer_id=A,observer_boot=1,report_seq=1,snapshot_at_ms=10,wifi_group=1,report_period_ms=10000,neighbors=[])
            packet={'data':base64.b64encode(encode_frame(report)).decode(),'freq':470.5}
            up.sendto(b'\x02\x11\x22\x00'+EUI+json.dumps({'rxpk':[packet]}).encode(),('127.0.0.1',self.udp)); self.assertEqual(up.recv(64),b'\x02\x11\x22\x01')
            down.sendto(b'\x02\x33\x44\x02'+EUI,('127.0.0.1',self.udp)); self.assertEqual(down.recv(64),b'\x02\x33\x44\x04')
            for invalid in ({'freq':0,'rfch':0},{'freq':float('nan'),'rfch':0},
                            {'freq':470.5000001,'rfch':0},{'freq':470.5,'rfch':2},
                            {'freq':470.5,'rfch':True},{'freq':470.5},
                            {'freq':470.5,'rfch':0,'powe':None},{'freq':470.5,'rfch':0,'powe':128},
                            {'freq':470.5,'rfch':0,'datr':'SF99BW125'},
                            {'freq':470.5,'rfch':0,'unexpected':1}):
                self.assertEqual(self.post(invalid)[0],400)
            down.settimeout(.1)
            with self.assertRaises(socket.timeout): down.recv(4096)
            down.settimeout(2)
            code,value=self.post(); self.assertEqual(code,200); entry=value['command']; pkt=down.recv(4096)
            txpk=json.loads(pkt[4:])['txpk']
            self.assertEqual({k:txpk[k] for k in expected},expected)
            self.assertEqual(entry['txpk'],{k:v for k,v in txpk.items() if k!='data'})
            self.assertEqual(entry['gateway_tx_token'],pkt[1:3].hex())
            self.assertEqual(entry['gateway_endpoint'],'%s:%d'%down.getsockname())
            down.sendto(b'\x02'+pkt[1:3]+b'\x05'+EUI+b'{"txpk_ack":{"error":"TX_FREQ"}}',('127.0.0.1',self.udp))
            history=self.wait(lambda x:x and x[0]['gateway_tx_status']=='rejected')[0]
            self.assertEqual(history['gateway_tx_error'],'TX_FREQ'); self.assertEqual(history['txpk'],entry['txpk'])
            self.assertEqual(history['gateway_tx_ack_token'],entry['gateway_tx_token']); self.assertEqual(history['gateway_tx_ack_eui'],EUI.hex())
            self.assertEqual(history['gateway_tx_ack_endpoint'],entry['gateway_endpoint'])
            down.settimeout(.2)
            with self.assertRaises(socket.timeout): down.recv(4096)
            code,override=self.post({'freq':475.25,'rfch':1}); self.assertEqual(code,200)
            packet=down.recv(4096); explicit=json.loads(packet[4:])['txpk']
            self.assertEqual((explicit['freq'],explicit['rfch']),(475.25,1))
            self.assertEqual(override['command']['tx_config_source'],'request')
            self.assertEqual(override['command']['txpk']['freq'],explicit['freq'])
        finally: up.close(); down.close()
    def test_legacy_default_startup(self): self.exercise(expected=mod.LEGACY_TX_CONFIG)
    def test_environment_startup_and_old_config_shape(self):
        config={'freq':471.3,'rfch':1,'powe':15,'modu':'LORA','datr':'SF7BW125','codr':'4/5','ipol':False,'ncrc':False}
        self.exercise(env_config=config,expected=config)
    def test_cli_overrides_environment(self):
        self.exercise(config={'freq':473.2,'rfch':0},env_config={'freq':471.3,'rfch':1},
                      expected=dict(mod.LEGACY_TX_CONFIG,freq=473.2,rfch=0))
    def test_invalid_startup_config_rejected(self):
        p=Path(self.tmp.name)/'bad.json'; p.write_text('{"freq":470.5,"rfch":8}',encoding='utf-8')
        env=dict(os.environ); env.pop('LORA_TX_CONFIG',None)
        r=subprocess.run([sys.executable,'-m','tools.mid_baseline.gateway_probe.topology_server','--tx-config',str(p)],cwd=ROOT,env=env,capture_output=True,text=True,timeout=5)
        self.assertNotEqual(r.returncode,0); self.assertIn('rfch',r.stderr)

if __name__=='__main__': unittest.main()
