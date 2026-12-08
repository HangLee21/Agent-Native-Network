import copy
import unittest
from packet_event_evidence import match_rx_local

A='02:00:00:00:00:01';B='02:00:00:00:00:02'
SOURCE={'origin':A,'origin_boot':7,'seq':8,'dst':B,'payload_hex':'6162'}
RECORD={'type':'event','session':'a'*32,'ordinal':10,'received_unix_ms':123456,
        'event':{'schema':'mid.serial.v1','event':'rx_local','node_id':B,'boot_id':9,**SOURCE}}

class PacketEvidenceTests(unittest.TestCase):
    def test_valid_and_distinct_provenance(self):
        got=match_rx_local(RECORD,SOURCE,B,9)
        self.assertEqual(got['kind'],'rx_local');self.assertEqual(got['source'],'packet_events_journal')
        self.assertNotEqual(got['kind'],'destination_received')
    def test_every_identity_and_shape_required(self):
        changes={'node_id':A,'boot_id':10,'origin':B,'origin_boot':8,'seq':9,'dst':A,'payload_hex':'00',
                 'event':'rx_relay','schema':'other'}
        for field,value in changes.items():
            with self.subTest(field=field):
                row=copy.deepcopy(RECORD);row['event'][field]=value
                self.assertIsNone(match_rx_local(row,SOURCE,B,9))
        for field,value in [('type','other'),('session',''),('ordinal',0),('received_unix_ms',None)]:
            row=copy.deepcopy(RECORD);row[field]=value
            self.assertIsNone(match_rx_local(row,SOURCE,B,9))

if __name__=='__main__':unittest.main()
