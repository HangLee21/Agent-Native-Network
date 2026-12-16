"""M-082 dual-run gateway channel; opt-in only."""


def public_event(event):
    kind = event['kind']
    if kind == 'source_accepted':
        return {'kind': kind, 'flow_id': event['flow_id'], 'request_id': event['request_id'],
                'data': {'origin': event['origin'], 'origin_boot': event['origin_boot'],
                         'seq': event['packet_seq'], 'dst': event['dst'], 'payload_hex': event['payload_hex']}}
    if kind in ('destination_received','board_received'):
        return {'kind': kind, 'flow_id': event['flow_id'], 'request_id': event['request_id'], 'data': event['receipt']}
    if kind in ('rejected', 'unknown', 'destination_unknown'):
        reason = {'rejected': 'source_rejected_before_dispatch', 'unknown': 'source_outcome_unknown',
                  'destination_unknown': 'destination_unconfirmed'}[kind]
        return {'kind': 'flow_failed' if kind == 'rejected' else 'flow_unknown',
                'flow_id': event['flow_id'], 'request_id': event['request_id'], 'data': {'reason': reason}}
    return None


class DualCloud:
    def __init__(self, cloud): self.cloud = cloud
    def resolution(self, identity, run_id, claim_id, plan):
        return self.cloud.post('/gateways/' + identity['gateway_id'] + '/runs/' + run_id + '/resolution',
                               {'site_id': identity['site_id'], 'claim_id': claim_id, 'plan': plan})
    def poll(self, identity, modes, nodes):
        if 'tailscale' not in modes: return None
        response = self.cloud.post('/gateways/' + identity['gateway_id'] + '/runs/poll',
                                   {'site_id': identity['site_id'], 'kind': 'two_source_once_v1'})
        offered = response.get('run')
        if offered is None: return None
        if not isinstance(offered, dict) or set(offered) != {'plan', 'claim_id'}: raise ValueError('invalid run response')
        return {'run': offered['plan'], 'claim_id': offered['claim_id']}
    def event(self, identity, snapshot, event, claim_id, cursor):
        body = public_event(event)
        if body is None: return False
        body.update(site_id=identity['site_id'], gateway_id=identity['gateway_id'], claim_id=claim_id, cursor=cursor)
        ack = self.cloud.post('/runs/' + snapshot['request_id'] + '/events', body)
        if ack.get('run_id') != snapshot['request_id'] or ack.get('cursor') != cursor or ack.get('accepted') is not True:
            raise ValueError('run event acknowledgement mismatch')
        return True
