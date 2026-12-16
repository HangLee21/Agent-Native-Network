import json,os,pathlib,struct,tempfile,threading,time,unittest,zlib
from rhf_downlink import Downlink,LRC3,LRA3
TARGET='02:00:00:00:00:8a';DEST='02:00:00:00:00:8b';ADDR=('127.0.0.1',43720)
class Sock:
 def __init__(self):self.sent=[]
 def sendto(self,data,addr):self.sent.append((data,addr));return len(data)
class State:
 def __init__(self):self.lock=threading.RLock();self.nodes={TARGET:{'boot':42,'seq':11,'received':time.monotonic(),'lora':{'freq':470.0,'datr':'SF7BW125'}}}
class Tests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.token=os.path.join(self.tmp.name,'token')
  with open(self.token,'w') as f:f.write('a'*64)
  self.sock=Sock();self.s=State();self.x=Downlink(self.s,self.sock,self.token)
 def tearDown(self):self.tmp.cleanup()
 def body(self):return {'operation':'send','target':TARGET,'dst':DEST,'payload_hex':'6869','ttl_ms':10000,'tx_config':{'freq':470.0,'rfch':0}}
 def test_token_and_pull_freshness(self):
  self.assertTrue(self.x.authorized('Bearer '+'a'*64));self.assertFalse(self.x.authorized('Bearer '+'b'*64));self.assertFalse(self.x.ready())
  with self.assertRaises(ValueError):self.x.submit(self.body())
  self.x.pull(ADDR);self.assertTrue(self.x.ready());self.x.pull_at-=31;self.assertFalse(self.x.ready())
 def test_wire_ack_receipt_and_duplicate_guard(self):
  self.x.pull(ADDR);entry=self.x.submit(self.body());wire,addr=self.sock.sent[0];self.assertEqual(addr,ADDR);self.assertEqual(wire[:1],b'\x02');self.assertEqual(wire[3:4],b'\x03')
  import base64
  obj=json.loads(wire[4:].decode());frame=base64.b64decode(obj['txpk']['data']);self.assertEqual(frame[:4],b'LRC3');self.assertEqual(len(frame),50);self.assertEqual(zlib.crc32(frame[:-4])&0xffffffff,struct.unpack('<I',frame[-4:])[0]);fields=LRC3.unpack(frame[:44]);self.assertEqual((fields[6],fields[7],fields[8]),(42,11,int(entry['cmd_id'],16)))
  with self.assertRaises(ValueError):self.x.submit(self.body())
  token=wire[1:3];ack=b'\x02'+token+b'\x05'+bytes.fromhex('0200000000000001')+b'{"txpk_ack":{"error":"NONE"}}'
  self.x.tx_ack(ack,('127.0.0.1',1));self.assertEqual(self.x.view()['commands'][0]['gateway_tx_status'],'pending')
  self.x.tx_ack(ack,ADDR);self.assertEqual(self.x.view()['commands'][0]['gateway_tx_status'],'accepted')
  raw=LRA3.pack(b'LRA3',1,3,48,bytes.fromhex(TARGET.replace(':','')),0,42,11,int(entry['cmd_id'],16),2,0,0,0);raw=raw[:-4]+struct.pack('<I',zlib.crc32(raw[:-4])&0xffffffff)
  self.x.receipt(raw[:-1]+b'\x00');self.assertIsNone(self.x.view()['commands'][0]['receipt']);self.x.receipt(raw);self.assertEqual(self.x.view()['commands'][0]['receipt']['status'],2)
 def test_bad_frequency_and_stale_anchor(self):
  self.x.pull(ADDR);bad=self.body();bad['tx_config']['freq']=470.5
  with self.assertRaises(ValueError):self.x.submit(bad)
  self.s.nodes[TARGET]['received']-=11
  with self.assertRaises(ValueError):self.x.submit(self.body())
  self.assertEqual(self.sock.sent,[])
 def test_target_radio_mismatch_never_transmits(self):
  self.x.pull(ADDR)
  for field,value in (('freq',470.5),('datr','SF8BW125'),('datr',None)):
   self.s.nodes[TARGET]['lora']={'freq':470.0,'datr':'SF7BW125'};self.s.nodes[TARGET]['lora'][field]=value
   with self.assertRaises(ValueError):self.x.submit(self.body())
  self.assertEqual(self.sock.sent,[])
if __name__=='__main__':unittest.main()
