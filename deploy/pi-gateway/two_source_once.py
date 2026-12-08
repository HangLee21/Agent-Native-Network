"""At-most-once two-source runner; transport integration is deliberately separate."""
from concurrent.futures import ThreadPoolExecutor, as_completed
import re
import time

from remote_execution import validate
from packet_event_evidence import board_receipt


def commands(run, identity):
    required = {'site_id', 'gateway_id', 'run_id', 'kind', 'flows'}
    if not isinstance(run, dict) or set(run) != required or run['kind'] != 'two_source_once_v1':
        raise ValueError('invalid dual run')
    if run['site_id'] != identity['site_id'] or run['gateway_id'] != identity['gateway_id']:
        raise ValueError('run identity mismatch')
    if not isinstance(run['run_id'], str) or not re.fullmatch(r'[A-Za-z0-9_-]{8,96}', run['run_id']):
        raise ValueError('invalid run identity')
    flows = run['flows']
    if not isinstance(flows, list) or len(flows) != 2:
        raise ValueError('exactly two flows required')
    result = []
    for flow in flows:
        if not isinstance(flow, dict) or set(flow) != {'flow_id', 'request_id', 'src', 'dst', 'payload_hex'}:
            raise ValueError('invalid flow')
        if not isinstance(flow['flow_id'], str) or not re.fullmatch(r'[A-Za-z0-9_-]{8,64}', flow['flow_id']):
            raise ValueError('invalid flow identity')
        if not isinstance(flow['request_id'], str) or not re.fullmatch(r'[A-Za-z0-9_-]{8,96}', flow['request_id']):
            raise ValueError('invalid packet identity')
        cmd = {'site_id': run['site_id'], 'gateway_id': run['gateway_id'], 'transport': 'tailscale',
               **{k: flow[k] for k in ('request_id', 'src', 'dst', 'payload_hex')}}
        validate(cmd, identity['site_id'], identity['gateway_id'])
        result.append((flow['flow_id'], cmd))
    if result[0][0] == result[1][0] or any(result[0][1][k] == result[1][1][k] for k in ('request_id', 'src')):
        raise ValueError('flow, packet and source identities must differ')
    return result


def execute(run, claim_id, identity, journal, adapters, monitor, execution_store=None):
    """Execute a fresh persisted claim exactly once; caller must own the control lock.

    Worker must recover_interrupted on startup and must not poll single packets
    concurrently. This function does not implement the server protocol.
    """
    flows = commands(run, identity)
    if not isinstance(claim_id, str) or not re.fullmatch(r'[0-9a-f]{64}', claim_id):
        raise ValueError('invalid claim')
    rid = run['run_id']
    reservation = journal.reserve_claim(rid, claim_id, run)
    if not reservation['created']:
        return journal.snapshot(rid)
    journal.record(rid, 'claim_persisted', {}, state='running', restoration='not_required')
    if execution_store is not None:
        try:
            execution_store.reserve_batch([cmd for _, cmd in flows], rid)
        except ValueError:
            for flow_id, cmd in flows:
                journal.record(rid, 'rejected', {'flow_id': flow_id, 'request_id': cmd['request_id'],
                                               'result': {'reason': 'request_identity_conflict'}})
            journal.record(rid, 'request_identity_conflict', {}, state='failed_safe', restoration='not_required')
            return journal.snapshot(rid)
    for flow_id, cmd in flows:
        journal.reserve_dispatch(rid, cmd['request_id'], flow_id)

    def send(item):
        flow_id, cmd = item
        try:
            result = adapters.execute(cmd, pre_dispatch=lambda: monitor.can_execute(cmd, ['tailscale']))
            if not isinstance(result, dict) or result.get('status') not in ('source_accepted', 'rejected', 'unknown'):
                raise ValueError('invalid source outcome')
            return flow_id, cmd, result
        except Exception:
            return flow_id, cmd, {'status': 'unknown', 'reason': 'execution_outcome_unknown'}

    received = []
    uncertain = False
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(send, item) for item in flows]
        for future in as_completed(futures):
            flow_id, cmd, result = future.result()
            status = result['status']
            if execution_store is not None:
                execution_store.complete_reserved(cmd['request_id'], result)
            fields = {'flow_id': flow_id, 'request_id': cmd['request_id'], 'src': cmd['src'],
                      'dst': cmd['dst'], 'payload_hex': cmd['payload_hex'], 'result': result}
            if status == 'source_accepted':
                fields.update(origin=cmd['src'], origin_boot=result.get('origin_boot'), packet_seq=result.get('packet_seq'))
            journal.record(rid, status, fields)
            if status == 'source_accepted':
                received.append((flow_id, cmd, result))
            elif status == 'unknown': uncertain = True
        def observe(item):
            flow_id, cmd, result = item
            deadline=time.monotonic()+60
            for attempt in range(4):
                diag={}
                try:
                    receipt=adapters.destination_receipt(cmd,result,diagnostics=diag,deadline=deadline)
                    if receipt:return flow_id,cmd,'destination_received',receipt,None
                    if diag.get('retryable') is not True:return flow_id,cmd,'destination_unknown',None,None
                    evidence,_=adapters.journal_observation(cmd,result,deadline=deadline)
                    if evidence is not None:
                        source={'origin':cmd['src'],'origin_boot':result['origin_boot'],'seq':result['packet_seq'],
                                'dst':cmd['dst'],'payload_hex':cmd['payload_hex']}
                        receipt=board_receipt(evidence,source,cmd['dst'])
                        if receipt:return flow_id,cmd,'board_received',receipt,evidence
                except Exception:return flow_id,cmd,'destination_unknown',None,None
                remaining=deadline-time.monotonic()
                if remaining<=0 or attempt==3:break
                time.sleep(min(2,remaining))
            return flow_id,cmd,'destination_unknown',None,None
        futures = [pool.submit(observe, item) for item in received]
        for future in as_completed(futures):
            flow_id, cmd, kind, receipt, provenance = future.result()
            journal.record(rid, kind,
                           {'flow_id': flow_id, 'request_id': cmd['request_id'], 'receipt': receipt, 'provenance': provenance})
            if not receipt: uncertain = True
    journal.record(rid, 'finished', {}, state='unknown' if uncertain else 'completed', restoration='not_required')
    return journal.snapshot(rid)
