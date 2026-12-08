import threading,unittest
from phase_reserving_client import PhaseReservingClient,PhaseReservationError

class Client:
    def __init__(self):self.calls=[]
    def call(self,*args,**kwargs):self.calls.append(args);return {'ok':True}

class Tests(unittest.TestCase):
    def test_only_send_requires_fresh_reservation(self):
        client=Client();calls=[]
        def reserve(src,dst,payload,rid):calls.append(rid);return {'run_id':'stage_01','packet_id':rid,'reserved':True,'fresh':True}
        proxy=PhaseReservingClient(client,'stage_01',reserve,threading.Event(),{('a','b','6869')})
        proxy.call('a','link_filter',{},'filter_01');proxy.call('a','send',{'dst':'b','payload_hex':'6869'},'packet_01')
        self.assertEqual(calls,['packet_01']);self.assertEqual(len(client.calls),2)
    def test_duplicate_and_stop_prevent_send(self):
        stop=threading.Event();client=Client()
        proxy=PhaseReservingClient(client,'stage_01',lambda src,dst,payload,rid:{'run_id':'stage_01','packet_id':rid,'reserved':True,'fresh':False},stop,{('a','b','6869')})
        with self.assertRaises(PhaseReservationError):proxy.call('a','send',{'dst':'b','payload_hex':'6869'},'packet_01')
        stop.set()
        with self.assertRaises(PhaseReservationError):proxy.call('a','send',{'dst':'b','payload_hex':'6869'},'packet_02')
        self.assertFalse(client.calls)
