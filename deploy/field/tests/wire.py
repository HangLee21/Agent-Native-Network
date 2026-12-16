import json,zlib,base64,time,struct,subprocess
from pathlib import Path
from telemetry import Flight,crc
from gps_feed import packet,MAC
from compat_decoder import decode_frame
from prior_decoder import decode_frame as old_decode
def mav(mid,p,extra):
    head=bytes([253,len(p),0,0,1,7,1,mid,0,0])
    return head+p+struct.pack('<H',crc(head[1:]+p+bytes([extra])))
def sample(fix):
    f=Flight()
    f.feed(mav(0,bytes([0,0,0,0,2,3,0,4,3]),50),10)
    f.feed(mav(24,struct.pack('<QiiiHHHHBB',123,312000000,-1214000000,-13000,102,168,232,9100,fix,12),24),10)
    f.feed(mav(1,bytes(30)+bytes([57]),124),10)
    return dict(f.snapshot(10),sysid=f.sysid,stamp=10)
info={'ok':True,'boot_id':777,'node_id':MAC,'node_number':16}
def wire(fix,wait,st):
    args=packet(sample(fix),10.25,info,1)['sample']
    return bytes.fromhex(subprocess.check_output([__import__('sys').argv[1],*map(str,args),str(wait),str(st)]).decode())
from compat_decoder import decode_frame
from tools.flight_link.appliance import State
from tools.mobile_gateway.topology_upload import clean_snapshot
class Fake:
 def health(self):return {}
for fix in (1,3):
 for st in (0,1):
    raw=wire(fix,500,st)
    r=decode_frame(raw)
    assert len(r['neighbors'])==(5 if st else 7) and len(raw)<=208 and old_decode(raw)['gps']['sats']==12
    assert r['gps']['sample_age_ms']==800 and r['status']['battery_pct']==57
    s=State('0011223344556677');s.downlink=Fake();s.pull=time.monotonic()
    s.ingest(dict(stat=1,size=len(raw),data=base64.b64encode(raw).decode()))
    row=clean_snapshot(s.topology())['reports'][0]
    assert 825<=row['gps_age_ms']<950 and row['status']['battery_pct']==57
    if fix==3:
        assert row['gps']['lon_e7']==-1214000000 and row['gps']['alt_m']==-13 and row['gps']['valid']
    else:assert not row['gps']['valid'] and 'lat_e7' not in row['gps']
    stale=wire(fix,4700,st)
    assert decode_frame(stale)['gps'] is None and decode_frame(stale)==old_decode(stale)
    try:decode_frame(raw[:-1]+bytes([raw[-1]^1]))
    except ValueError:pass
    else:raise AssertionError('CRC')
    print('ok',fix,st,len(raw))
assert packet(sample(3),16,info,2) is None and packet(sample(3),10,dict(info,node_number=1),2) is None
assert packet(dict(sample(3),sysid=8),10,info,2) is None
print('PASS synthetic MAVLink > serial sample > host C LRN1 > gateway > clean_snapshot')
