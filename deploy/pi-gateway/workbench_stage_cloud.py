"""Cloud channel for the in-development workbench_stage_v1 contract.

Requires the real shared-owner host; this module does not itself establish one.
Do not enable against field hardware before contract and deployment review.
"""
from one_owner import OneOwner

class WorkbenchStageCloud:
    def __init__(self, cloud, owner, *, task_modes=None):
        if not isinstance(owner,OneOwner): raise ValueError('shared workbench owner required')
        if task_modes is not None and task_modes != ['four_flow_v1']:
            raise ValueError('invalid explicitly supported task modes')
        self.cloud, self.owner = cloud, owner
        self.task_modes = task_modes

    def poll(self, identity):
        body={'site_id':identity['site_id'],'kind':'workbench_stage_v1','owner_contract':'workbench_shared_owner_v1'}
        if self.task_modes is not None:body['task_modes']=self.task_modes
        result=self.cloud.post('/gateways/'+identity['gateway_id']+'/stages/poll',body)
        offered=result.get('stage')
        if offered is None:return None
        if not isinstance(offered,dict) or set(offered)!={'plan','claim_id'}:raise ValueError('invalid stage claim')
        return offered

    def control(self, identity, plan, claim):
        run=plan['run_id']
        reply=self.cloud.post('/gateways/'+identity['gateway_id']+'/stages/'+run+'/control',
                              {'site_id':identity['site_id'],'claim_id':claim,'plan':plan})
        if reply.get('run_id')!=run or type(reply.get('stop_requested')) is not bool:raise ValueError('invalid stage control')
        return reply

    def reserve(self, identity, plan, claim, packet_id, flow_id=None):
        body={'site_id':identity['site_id'],'claim_id':claim,'plan':plan,'packet_id':packet_id}
        if flow_id is not None:body['flow_id']=flow_id
        reply=self.cloud.post('/gateways/'+identity['gateway_id']+'/stages/'+plan['run_id']+'/reserve',body)
        allowed={'run_id','packet_id','reserved','fresh'}
        if flow_id is not None and 'flow_id' in reply:allowed.add('flow_id')
        if (set(reply)!=allowed or reply['run_id']!=plan['run_id'] or ('flow_id' in reply and reply['flow_id']!=flow_id) or
                reply['packet_id']!=packet_id or type(reply['reserved']) is not bool or type(reply['fresh']) is not bool):
            raise ValueError('invalid stage reservation response')
        return reply

    def event(self, identity, plan, claim, cursor, kind, data):
        run=plan['run_id']
        reply=self.cloud.post('/stages/'+run+'/events',{'site_id':identity['site_id'],
            'gateway_id':identity['gateway_id'],'claim_id':claim,'cursor':cursor,'kind':kind,'data':data})
        if reply.get('run_id')!=run or reply.get('cursor')!=cursor or reply.get('accepted') is not True:
            raise ValueError('stage event acknowledgement mismatch')
        return reply

    def resolution(self, identity, plan, claim):
        run=plan['run_id']
        reply=self.cloud.post('/gateways/'+identity['gateway_id']+'/stages/'+run+'/resolution',
                               {'site_id':identity['site_id'],'claim_id':claim,'plan':plan})
        if reply.get('run_id')!=run or type(reply.get('resolved')) is not bool:raise ValueError('invalid stage resolution')
        return reply
