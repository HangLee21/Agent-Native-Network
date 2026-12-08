"""Simulation-only E1 stage HTTP channel; never bind a real device client."""

class StageCloudSimulation:
    simulation_only=True
    def __init__(self, cloud): self.cloud=cloud;self.plans={}
    def poll(self, identity, modes, nodes):
        if 'tailscale' not in modes:return None
        reply=self.cloud.post('/gateways/'+identity['gateway_id']+'/stages/poll',
            {'site_id':identity['site_id'],'kind':'safe_stage_v1','execution':'simulation_only',
             'capabilities':['safe_phase_v1','guarded_send_v1']})
        if reply.get('simulation_only') is not True:raise ValueError('not a simulation endpoint')
        offered=reply.get('run')
        if offered is None:return None
        if not isinstance(offered,dict) or set(offered)!={'plan','claim_id'} or offered['plan'].get('simulation_only') is not True:
            raise ValueError('invalid simulated claim')
        plan=offered['plan'];self.plans[plan['run_id']]=plan
        return {'run':plan,'claim_id':offered['claim_id']}
    def stop_requested(self,identity,rid,claim):
        reply=self.cloud.post('/gateways/'+identity['gateway_id']+'/stages/'+rid+'/control',
                              {'site_id':identity['site_id'],'claim_id':claim,'plan':self.plans[rid]})
        if reply.get('run_id')!=rid or reply.get('simulation_only') is not True or type(reply.get('stop_requested')) is not bool:
            raise ValueError('invalid simulated stop response')
        return reply['stop_requested']
    def resolution(self,identity,rid,claim,plan):
        return self.cloud.post('/gateways/'+identity['gateway_id']+'/stages/'+rid+'/resolution',
                               {'site_id':identity['site_id'],'claim_id':claim,'plan':plan})
    def reserve(self,identity,rid,claim,plan,packet_id,phase):
        reply=self.cloud.post('/gateways/'+identity['gateway_id']+'/stages/'+rid+'/reserve',
            {'site_id':identity['site_id'],'claim_id':claim,'plan':plan,'packet_id':packet_id,'phase_index':phase})
        return (reply.get('simulation_only') is True and reply.get('run_id')==rid and
                reply.get('packet_id')==packet_id and reply.get('reserved') is True and reply.get('fresh') is True)
    def event(self,identity,snapshot,event,claim,cursor):
        kind=event['kind']; packet=None
        if kind in ('phase_transitioning','phase_applied_expected'):
            data={'phase_index':event['phase']}
        elif kind=='source_accepted':
            packet=event['request_id'];data={'origin':event['origin'],'origin_boot':event['origin_boot'],
                'seq':event['packet_seq'],'dst':event['dst'],'payload_hex':event['payload_hex']}
        elif kind=='destination_received':
            packet=event['request_id'];data=event['receipt']
        elif kind in ('destination_unknown','source_unknown'):
            kind='packet_unknown';packet=event['request_id'];data={'reason':'not_observed'}
        elif kind=='restoration_started':data={}
        elif kind=='restoration_restored':data={'evidence':'synthetic_fixture'}
        elif kind=='restoration_unknown':data={'reason':'unconfirmed'}
        elif kind=='finished':data={'outcome':event.get('outcome') if event.get('outcome') in ('completed','stopped','unknown') else 'unknown'}
        else:return False
        body={'site_id':identity['site_id'],'gateway_id':identity['gateway_id'],'claim_id':claim,'cursor':cursor,
              'kind':kind,'packet_id':packet,'data':data,'simulation_only':True}
        reply=self.cloud.post('/stages/'+snapshot['request_id']+'/events',body)
        if reply.get('run_id')!=snapshot['request_id'] or reply.get('cursor')!=cursor or reply.get('accepted') is not True:
            raise ValueError('invalid simulated event ack')
        return True
