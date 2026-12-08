"""Reserve every cloud-stage packet before delegating to the real injector.

The host must activate the binding before starting MobilityRunner and retain it
until that run has stopped and restoration is confirmed.  A failed or lost
reservation response never authorizes a send.  This is an injectable adapter;
it does not create a cloud endpoint or modify the local-only workbench.
"""
import threading

class ReservationUnconfirmed(RuntimeError): pass

class StageReservingInjector:
    def __init__(self, injector):
        self._injector = injector
        self._lock = threading.RLock()
        self._binding = None
        self._deferred_owner = None

    def __getattr__(self, name): return getattr(self._injector, name)

    def bind(self, run_id, reserve, *, allowed):
        if not isinstance(run_id,str) or not run_id or not callable(reserve) or not isinstance(allowed,set) or not allowed:
            raise ValueError('invalid stage binding')
        with self._lock:
            if self._binding is not None: raise ValueError('stage binding already active')
            self._binding = (run_id, reserve, allowed)

    def unbind(self, run_id, *, restoration_confirmed):
        with self._lock:
            if self._binding is None or self._binding[0] != run_id: raise ValueError('stage binding mismatch')
            if restoration_confirmed is not True: raise ValueError('stage restoration unconfirmed')
            if self._deferred_owner is not None:raise ValueError('stage guard still held')
            self._binding = None

    def release_mobility(self, owner):
        with self._lock:
            if self._binding is None:return self._injector.release_mobility(owner)
            if self._injector.mobility_owner!=owner or self._deferred_owner is not None:
                raise ValueError('stage guard owner mismatch')
            # Runner has restored filters; retain its persistent guard until
            # cloud terminal ACK or an independently reviewed resolution.
            self._deferred_owner=owner

    def release_deferred(self, run_id):
        with self._lock:
            if self._binding is None or self._binding[0]!=run_id or self._deferred_owner is None:
                raise ValueError('stage deferred guard unavailable')
            self._injector.release_mobility(self._deferred_owner)
            self._deferred_owner=None

    def send(self, origin, dst, payload_hex, request_id, **kwargs):
        with self._lock:
            binding = self._binding
            if binding is not None:
                if kwargs.get('_owner') is None: raise ReservationUnconfirmed('stage owner required')
                if (origin,dst,payload_hex.lower()) not in binding[2]: raise ReservationUnconfirmed('stage flow identity mismatch')
                cancel = kwargs.get('_cancel_event')
                if cancel is not None and cancel.is_set(): raise ReservationUnconfirmed('stopped before reservation')
                try:
                    reply = binding[1](request_id)
                except Exception as exc:
                    raise ReservationUnconfirmed('packet reservation outcome unknown') from exc
                if not isinstance(reply,dict) or reply.get('run_id') != binding[0] or reply.get('packet_id') != request_id or reply.get('reserved') is not True or reply.get('fresh') is not True:
                    raise ReservationUnconfirmed('packet reservation not fresh or unconfirmed')
                if cancel is not None and cancel.is_set(): raise ReservationUnconfirmed('stopped after reservation')
            return self._injector.send(origin, dst, payload_hex, request_id, **kwargs)

    def reserve_direct(self, origin, dst, payload_hex, request_id):
        """Used by the original phase_demo client, which sends via its factory."""
        with self._lock:
            binding=self._binding
            if binding is None or (origin,dst,payload_hex.lower()) not in binding[2]:
                raise ReservationUnconfirmed('stage flow identity mismatch')
            try:reply=binding[1](request_id,origin=origin,dst=dst)
            except Exception as exc:raise ReservationUnconfirmed('packet reservation outcome unknown') from exc
            if (not isinstance(reply,dict) or reply.get('run_id')!=binding[0] or reply.get('packet_id')!=request_id or
                    reply.get('reserved') is not True or reply.get('fresh') is not True):
                raise ReservationUnconfirmed('packet reservation not fresh or unconfirmed')
            return reply
