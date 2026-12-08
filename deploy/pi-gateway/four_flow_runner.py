"""Bridge original four-node phase_demo into the shared stage owner.

This preserves its legacy, non-atomic filter semantics. It is opt-in and does
not provide a remote phase barrier or claim physical delivery from acceptance.
"""
import hashlib, threading
from pathlib import Path
from phase_reserving_client import PhaseReservingClient

class FourFlowRunner:
    def __init__(self, injector, factory, directory):
        self.injector,self.factory,self.directory=injector,factory,Path(directory)
        self.lock=threading.RLock();self.stop_event=threading.Event();self.thread=None
        self.data={'run_id':None,'state':'idle','restoration':'not_required'}
        self.event=lambda kind,**fields:None
    def status(self):
        with self.lock:return dict(self.data)
    def start_request(self,task):
        from tools.mobile_gateway import phase_demo,phase_receipts
        if not isinstance(task,dict) or task.get('mode')!='four_flow_v1':raise ValueError('four-flow task required')
        body={k:v for k,v in task.items() if k!='mode'};nodes,payload=phase_demo.validate(body)
        rid=body['request_id'];db=self.directory/(rid+'.phase.sqlite');receipts=self.directory/(rid+'.receipts.sqlite')
        if db.exists() or receipts.exists():raise ValueError('phase task identity already used')
        self.directory.mkdir(parents=True,exist_ok=True)
        with self.lock:
            if self.data['state'] in ('running','stopping'):raise ValueError('phase already running')
            self.injector.reserve_mobility(rid);self.stop_event.clear()
            self.data={'run_id':rid,'state':'running','restoration':'armed','completion_reason':None}
        allowed={(nodes['A'],nodes['B'],payload),(nodes['C'],nodes['D'],payload)}
        def factory():
            return PhaseReservingClient(self.factory(),rid,self.injector.reserve_direct,self.stop_event,allowed)
        def receipt_emit(item):
            if item.get('kind')=='destination_received':
                fields=dict(item);fields.pop('kind',None)
                if fields.get('payload_sha256')!=hashlib.sha256(bytes.fromhex(payload)).hexdigest():return
                fields['payload_hex']=payload;self.event('destination_received',**fields)
        collector=phase_receipts.Collector(receipts,self.factory,payload,receipt_emit)
        def emit(item):
            kind=item['kind'];fields={k:v for k,v in item.items() if k not in ('kind','at_ms')}
            if kind=='phase_transitioning':self.event(kind,target_phase_index=fields['phase'])
            elif kind=='phase_applied':self.event(kind,phase=fields['phase'])
            elif kind=='source_accepted':
                if fields.get('payload_sha256')!=hashlib.sha256(bytes.fromhex(payload)).hexdigest():raise ValueError('phase payload mismatch')
                self.event('packet_submitted',request_id=fields['request_id'],origin=fields['origin'],origin_boot=fields['origin_boot'],seq=fields['seq'],dst=fields['dst'],payload_hex=payload)
                if not collector.add(item):raise ValueError('phase receipt tracking unavailable')
            elif kind=='restoration_started':self.event(kind)
        def run():
            result=None
            try:result=phase_demo.run(factory,db,body,stop=self.stop_event,emit=emit)
            finally:
                collector.finish()
                confirmed=isinstance(result,dict) and result.get('restoration') in ('restored','not_needed') and result.get('journal_failed') is False
                if confirmed:self.injector.release_mobility(rid)
                with self.lock:
                    self.data.update(state=('completed' if confirmed and result.get('state') in ('completed','stopped') else 'failed'),
                                     restoration=('restored' if confirmed and result.get('restoration')=='restored' else 'not_required' if confirmed else 'failed'),
                                     completion_reason=('stopped' if confirmed and result.get('state')=='stopped' else 'finished' if confirmed and result.get('state')=='completed' else 'failed'))
        self.thread=threading.Thread(target=run,name='four-flow-stage',daemon=True);self.thread.start()
        return self.status()
    def stop(self):
        with self.lock:
            if self.data['state']=='running':self.data['state']='stopping';self.stop_event.set()
        return self.status()
    def close(self):
        self.stop()
        if self.thread:self.thread.join()
