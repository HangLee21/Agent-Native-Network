"""Read-only regressions for a retained cache window and late matching reply."""
import hashlib
import tempfile
import time
import unittest
from pathlib import Path
from tools.mobile_gateway.inject import SerialInjector
from tools.mobile_gateway.packet_receipts import PacketReceiptCollector
from tools.mobile_gateway.packets import PacketStore

SRC='02:00:00:00:00:03'
DST='02:00:00:00:00:01'
PAYLOAD='74657374'

class Tests(unittest.TestCase):
    def test_lookup_exact_injection_ignores_clock_and_unrelated_records(self):
        with tempfile.TemporaryDirectory() as temp:
            store=PacketStore(Path(temp)/'packets.sqlite3')
            try:
                receipt={'origin':SRC,'dst':DST,'origin_boot':101,'seq':42,
                         'payload_hex':PAYLOAD,'kind':'destination_received','cursor':128}
                store.add(receipt,SRC,observed_at=1)
                receipt['seq']=41;store.add(receipt,DST,observed_at=9999999999999)
                injection={'origin':SRC,'dst':DST,'origin_boot':101,'packet_seq':42,
                           'payload_sha256':hashlib.sha256(bytes.fromhex(PAYLOAD)).hexdigest()}
                self.assertIsNone(store.injection_receipt(injection))
                receipt['seq']=42;store.add(receipt,DST,observed_at=2)
                found=store.injection_receipt(injection)
                self.assertEqual((found['seq'],found['observer_node'],found['observed_at']),(42,DST,2))
                self.assertIsNone(store.injection_receipt(dict(injection,payload_sha256='0'*64)))
            finally: store.close()

    def run_case(self, matched, *, slow=False, mismatch=False):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); calls=[]
            class Board:
                def call(self,mac,cmd,args,request_id,**kwargs):
                    calls.append(cmd)
                    if cmd=='info': return {'boot_id':202}
                    if cmd!='cached_find': raise AssertionError(cmd)
                    if slow: time.sleep(.15)
                    row={'at_ms':1000,'cursor':128,'dst':DST,'kind':'destination_received',
                         'origin':SRC,'origin_boot':101,'payload_hex':PAYLOAD,'segment':1,'seq':42}
                    if mismatch: row['seq']-=1
                    rows=[row] if matched else []
                    return {'observer':DST,'boot_id':202,'source':'reader_cache','age_ms':10,
                            'gap':True,'records':rows,'match_count':len(rows),'matches_truncated':False}
            injector=SerialInjector(root/'inject.json',tailnet_factory=lambda _:Board())
            injector.config=lambda: {'transport':'tailscale','tailnet_config':'unused'}
            store=PacketStore(root/'packets.sqlite3')
            collector=PacketReceiptCollector(injector,store,deadline_s=.1 if slow or not matched else 2,retry_s=.01)
            result={'accepted':True,'transport':'tailscale','request_id':'receipt-test-01','origin':SRC,'dst':DST,
                    'origin_boot':101,'seq':42,'payload_sha256':hashlib.sha256(bytes.fromhex(PAYLOAD)).hexdigest(),
                    'receipt_start':None,'receipt_strategy':'cache_or_legacy_after_send'}
            try:
                self.assertTrue(collector.enqueue(result,PAYLOAD,request_id=result['request_id'],origin=SRC,dst=DST))
                deadline=time.monotonic()+3
                while time.monotonic()<deadline:
                    state=collector.status(result['request_id'])
                    if state['state'] in ('observed','unknown'): break
                    time.sleep(.01)
                self.assertEqual(state['state'],'observed' if matched and not mismatch else 'unknown')
                self.assertTrue(state['cache_history_gap'])
                self.assertEqual(state['reason'],'destination_reply_invalid' if mismatch else None if matched else 'cache_scan_incomplete')
                self.assertEqual(len(store.query()['items']),1 if matched and not mismatch else 0)
                self.assertEqual(calls[0],'info')
                self.assertTrue(calls[1:] and all(cmd=='cached_find' for cmd in calls[1:]))
            finally:
                collector.close();store.close()

    def test_matching_row_with_historical_gap_is_received(self): self.run_case(True)
    def test_absent_row_with_historical_gap_stays_unknown(self): self.run_case(False)
    def test_matching_reply_finishing_at_deadline_is_not_discarded(self): self.run_case(True,slow=True)
    def test_wrong_packet_sequence_is_never_delivery(self): self.run_case(True,mismatch=True)

if __name__=='__main__': unittest.main()
