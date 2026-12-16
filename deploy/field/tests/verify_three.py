"""Offline check of the active rover assignments. Only Fake.sendto runs."""

import json

from test_mac import Fake,PLAN
active={9:471.5,10:470.0,16:470.2}
assert set(active) <= {entry[0] for entry in PLAN}
for node,mac,khz in PLAN:
    if node not in active:continue
    assert active[node]==khz/1000
    for freq in active.values():
        f=Fake(mac,node,freq)
        if freq==470.0 or freq==active[node]:
            assert f.monitor()
            assert f.issue()['status']=='submitted'
            pkt,=f.sent
            tx=json.loads(pkt[4:])['txpk']
            assert tx['freq']==freq and tx['rfch']==0
        else:
            assert not f.monitor()
            assert f.issue()['status']=='rejected' and not f.sent
    print(node,active[node],'OK')
assert len(set(active.values()))==3
