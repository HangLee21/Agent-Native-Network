import threading, unittest
from stage_reserving_injector import StageReservingInjector, ReservationUnconfirmed

class Injector:
    def __init__(self):self.calls=[]
    def send(self,*args,**kwargs):self.calls.append((args,kwargs));return {'status':'accepted'}

class ReserveTests(unittest.TestCase):
    def test_every_packet_reserved_before_single_send(self):
        raw=Injector();wrapped=StageReservingInjector(raw);seen=[]
        def reserve(packet):
            self.assertEqual(len(raw.calls),len(seen));seen.append(packet)
            return {'run_id':'stage_01','packet_id':packet,'reserved':True,'fresh':True}
        wrapped.bind('stage_01',reserve,allowed={('a','b','6869')})
        for packet in ('packet_01','packet_02'):
            wrapped.send('a','b','6869',packet,_owner='local-run')
        self.assertEqual(seen,['packet_01','packet_02']);self.assertEqual(len(raw.calls),2)
        with self.assertRaises(ValueError):wrapped.unbind('stage_01',restoration_confirmed=False)
        wrapped.unbind('stage_01',restoration_confirmed=True)

    def test_lost_or_duplicate_ack_and_cancel_never_send(self):
        for reply in (None, {'run_id':'stage_01','packet_id':'packet_01','reserved':True,'fresh':False},
                      {'run_id':'stage_01','packet_id':'different','reserved':True,'fresh':True},
                      {'run_id':'wrong','packet_id':'packet_01','reserved':True,'fresh':True}):
            raw=Injector();wrapped=StageReservingInjector(raw);wrapped.bind('stage_01',lambda _:reply,allowed={('a','b','6869')})
            with self.assertRaises(ReservationUnconfirmed):wrapped.send('a','b','6869','packet_01',_owner='local-run')
            self.assertFalse(raw.calls)
        raw=Injector();wrapped=StageReservingInjector(raw)
        def lost(_): raise TimeoutError('response lost')
        wrapped.bind('stage_01',lost,allowed={('a','b','6869')})
        with self.assertRaises(ReservationUnconfirmed):wrapped.send('a','b','6869','packet_01',_owner='local-run')
        self.assertFalse(raw.calls)
        raw=Injector();wrapped=StageReservingInjector(raw);cancel=threading.Event()
        def stop_during_reserve(packet):cancel.set();return {'run_id':'stage_01','packet_id':packet,'reserved':True,'fresh':True}
        wrapped.bind('stage_01',stop_during_reserve,allowed={('a','b','6869')})
        with self.assertRaises(ReservationUnconfirmed):wrapped.send('a','b','6869','packet_01',_owner='local-run',_cancel_event=cancel)
        self.assertFalse(raw.calls)
