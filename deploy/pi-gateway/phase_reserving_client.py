"""Packet reservation for the legacy four-node phase_demo client factory.

Only `send` is intercepted. Filter and read-only commands retain the original
client contract. The caller supplies a stage-bound reserve callback and stop
event; this adapter does not provide a remote phase barrier.
"""
class PhaseReservationError(RuntimeError): pass

class PhaseReservingClient:
    def __init__(self, client, run_id, reserve, stop, allowed):
        if not isinstance(allowed,set) or not allowed:raise ValueError('explicit flow identities required')
        self.client,self.run_id,self.reserve,self.stop,self.allowed=client,run_id,reserve,stop,allowed
    def __getattr__(self,name):return getattr(self.client,name)
    def call(self,mac,cmd,args,request_id,**kwargs):
        if cmd=='send':
            if not isinstance(args,dict) or (mac,args.get('dst'),args.get('payload_hex')) not in self.allowed:
                raise PhaseReservationError('flow identity mismatch')
            if self.stop.is_set():raise PhaseReservationError('stopped before reservation')
            try:reply=self.reserve(mac,args['dst'],args['payload_hex'],request_id)
            except Exception as exc:raise PhaseReservationError('reservation outcome unknown') from exc
            if (not isinstance(reply,dict) or reply.get('run_id')!=self.run_id or reply.get('packet_id')!=request_id or
                    reply.get('reserved') is not True or reply.get('fresh') is not True):
                raise PhaseReservationError('reservation not fresh or unconfirmed')
            if self.stop.is_set():raise PhaseReservationError('stopped after reservation')
        return self.client.call(mac,cmd,args,request_id,**kwargs)
