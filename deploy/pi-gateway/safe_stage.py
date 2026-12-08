"""Bounded stage execution over an explicitly attested safe controller client.

No legacy send or filter fallback. The supplied client must enforce both the
reviewed ingress epoch and controller entry epoch. This module is not enabled
by the production worker until an audited client and cloud contract are wired.
"""
import re
import math
import time
import uuid

from stage_plan import compile_plan

TTL_MS = 120000
LOCAL_BUDGET_S = 70


def execute(run_id, body, client, journal, execution_store, stop, *, clock=time.monotonic, wait=None,
            checkpoint=None, reserve_remote=None):
    if not isinstance(run_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{8,96}', run_id): raise ValueError('invalid run id')
    if not isinstance(body, dict) or set(body) != {'plan', 'payload_hex'}: raise ValueError('invalid stage body')
    payload = body['payload_hex']
    if not isinstance(payload, str) or not re.fullmatch(r'(?:[0-9a-f]{2}){1,124}', payload): raise ValueError('invalid payload')
    plan = compile_plan(body['plan'], client.nodes)
    if plan['duration_ms'] is not None and plan['duration_ms'] > 60000: raise ValueError('safe stage duration exceeds 60 seconds')
    wait = wait or stop.wait
    if journal.snapshot(run_id) is None: raise ValueError('claim must be durably reserved first')
    journal.record(run_id, 'preflight_started', {}, state='running', restoration='not_required')
    boots, permits, armed, uncertain, phase, accepted = {}, {}, [], False, -1, []
    started = None
    def call(node, command, args, request_id=None):
        return client.call(node, command, args, request_id or uuid.uuid4().hex, timeout=12)
    try:
        for node in plan['nodes']:
            if stop.is_set(): break
            if client.entry_attested(node) is not True: raise ValueError('secure_entry_unavailable')
            info = call(node, 'info', {})
            caps = info.get('tailnet_control', {}) if isinstance(info, dict) else {}
            if (info.get('ok') is not True or info.get('cmd') != 'info' or info.get('node_id') != node or
                    type(info.get('boot_id')) is not int or not 1 <= info['boot_id'] <= 0xffffffff or
                    info.get('link_filter_enabled') is not False or info.get('mode') != 'active' or info.get('radio') is not True or
                    info.get('stopping') is True or info.get('locked_until_reset') is True or
                    info.get('link_mode_active') != 'espnow' or not isinstance(caps, dict) or
                    caps.get('safe_phase_v1') is not True or caps.get('guarded_send_v1') is not True or
                    caps.get('filter_lease_supported') is not True or type(caps.get('ttl_max_ms')) is not int or caps['ttl_max_ms'] < TTL_MS or
                    type(caps.get('legacy_gate_generation')) is not int or
                    caps.get('lease_state') != 'none' or caps.get('lease_id') is not None):
                raise ValueError('safe_controller_unavailable')
            boots[node] = info['boot_id']
        if stop.is_set():
            raise InterruptedError('stopped_before_write')
        for phase, step in enumerate(plan['phases']):
            if stop.is_set(): break
            seq = journal.record(run_id, 'phase_transitioning', {'phase':phase}, restoration='armed')
            if checkpoint and not checkpoint(seq): break
            if phase:
                prepared = {}
                for node in armed:
                    if stop.is_set(): break
                    p = permits[node]
                    reply = call(node, 'phase_prepare', {'lease_id':run_id,'expected_boot':boots[node],
                                 'expected_generation':p['generation'],'ttl_ms':TTL_MS})
                    if (type(reply.get('generation')) is not int or reply['generation'] != p['generation']+1 or
                            not re.fullmatch(r'[0-9a-f]{32}', str(reply.get('token',''))) or
                            type(reply.get('expires_boottime')) not in (int,float) or not math.isfinite(reply['expires_boottime'])):
                        raise ValueError('phase_prepare_unconfirmed')
                    prepared[node] = reply
                if stop.is_set(): break
                permits = prepared
            else:
                started = clock()
                # Close all nodes on uncertain/open-in-flight responses to create tombstones.
                armed = list(plan['nodes'])
            for node in plan['nodes']:
                if stop.is_set(): break
                if clock()-started >= LOCAL_BUDGET_S: raise ValueError('local_lease_budget_expired')
                journal.record(run_id, 'filter_write_reserved', {'phase':phase,'observer':node})
                if phase == 0:
                    reply = call(node, 'safe_open', {'lease_id':run_id,'expected_boot':boots[node],
                                 'allow':step['expected_allow'][node],'ttl_ms':TTL_MS})
                    if (reply.get('generation') != 0 or not re.fullmatch(r'[0-9a-f]{32}', str(reply.get('token',''))) or
                            type(reply.get('expires_boottime')) not in (int,float) or not math.isfinite(reply['expires_boottime'])):
                        raise ValueError('safe_open_unconfirmed')
                    permits[node] = reply
                else:
                    permit = permits[node]
                    result = call(node, 'phase_apply', {'lease_id':run_id,'expected_boot':boots[node],
                         'generation':permit['generation'],'token':permit['token'],'allow':step['expected_allow'][node]})
                    if result.get('applied') is not True or result.get('generation') != permit['generation']:
                        raise ValueError('phase_apply_unconfirmed')
            if stop.is_set(): break
            seq = journal.record(run_id, 'phase_applied_expected', {'phase':phase,'expected_allow':step['expected_allow']})
            if checkpoint and not checkpoint(seq): break
            phase_start = clock()
            phase_end = phase_start + ((plan['phases'][phase+1]['at_ms']-step['at_ms'])/1000 if phase+1<len(plan['phases'])
                                       else (plan['duration_ms']-step['at_ms'])/1000 if plan['duration_ms'] is not None else 0)
            sent = False
            while not stop.is_set() and step['expected_reachable'] and (not sent or clock() < phase_end):
                if clock()-started >= LOCAL_BUDGET_S: raise ValueError('local_lease_budget_expired')
                packet_id = 'st_' + uuid.uuid4().hex
                command = {'site_id':'stage_local','gateway_id':'stage_local','transport':'tailscale','request_id':packet_id,
                           'src':plan['origin'],'dst':plan['dst'],'payload_hex':payload}
                execution_store.reserve_batch([command], run_id)
                journal.reserve_dispatch(run_id, packet_id, 'flow_001')
                if stop.is_set():
                    execution_store.complete_reserved(packet_id, {'status':'rejected','reason':'stopped_before_send'})
                    break
                if reserve_remote is not None:
                    try:
                        if reserve_remote(packet_id, phase) is not True: raise ValueError('remote reservation not fresh')
                    except Exception:
                        uncertain = True
                        execution_store.complete_reserved(packet_id, {'status':'unknown','reason':'remote_reservation_unconfirmed'})
                        raise
                p = permits[plan['origin']]
                try:
                    reply = call(plan['origin'], 'send_leased', {'lease_id':run_id,'expected_boot':boots[plan['origin']],
                                 'generation':p['generation'],'token':p['token'],'dst':plan['dst'],'payload_hex':payload}, packet_id)
                    if (reply.get('ok') is not True or reply.get('cmd') != 'send' or reply.get('origin') != plan['origin'] or
                            reply.get('origin_boot') != boots[plan['origin']] or reply.get('dst') != plan['dst'] or
                            type(reply.get('packet_seq')) is not int or not 1 <= reply['packet_seq'] <= 0xffffffff):
                        raise ValueError('source_identity_unconfirmed')
                    result = {'status':'source_accepted','origin_boot':reply['origin_boot'],'packet_seq':reply['packet_seq']}
                except Exception:
                    uncertain = True
                    execution_store.complete_reserved(packet_id, {'status':'unknown','reason':'send_unconfirmed'})
                    journal.record(run_id, 'source_unknown', {'phase':phase,'flow_id':'flow_001','request_id':packet_id})
                    raise
                execution_store.complete_reserved(packet_id, result)
                journal.record(run_id, 'source_accepted', {'phase':phase,'flow_id':'flow_001','request_id':packet_id,
                               'origin':plan['origin'],'dst':plan['dst'],'payload_hex':payload,**result})
                accepted.append((phase, packet_id, result))
                sent = True
                if plan['send_policy'] == 'once': break
                delay = min(plan['interval_ms']/1000, max(0, phase_end-clock()))
                if delay: wait(delay)
            if not step['expected_reachable'] and phase_end > clock(): wait(phase_end-clock())
        outcome = 'stopped' if stop.is_set() else 'completed'
    except Exception as exc:
        uncertain = bool(armed)
        outcome = 'unknown' if uncertain else 'stopped' if stop.is_set() else 'failed_safe'
        journal.record(run_id, 'stage_error', {'reason':str(exc)[:160]})
    finally:
        if armed:
            journal.record(run_id, 'restoration_started', {}, restoration='restoring')
            for node in reversed(armed):
                try:
                    closed = call(node, 'safe_close', {'lease_id':run_id})
                    if closed.get('closed') is not True: raise ValueError('close_unconfirmed')
                    info = call(node, 'info', {})
                    caps = info.get('tailnet_control', {}) if isinstance(info, dict) else {}
                    if (info.get('ok') is not True or info.get('cmd') != 'info' or info.get('node_id') != node or info.get('boot_id') != boots[node] or
                            info.get('link_filter_enabled') is not False or not isinstance(caps, dict) or
                            caps.get('lease_state') != 'none' or caps.get('lease_id') is not None or
                            caps.get('legacy_control_fenced') is not True or type(caps.get('legacy_gate_generation')) is not int):
                        raise ValueError('restoration_unconfirmed')
                except Exception:
                    uncertain = True
            if uncertain: outcome = 'unknown'
        restoration_uncertain = uncertain
        for packet_phase, packet_id, result in accepted:
            receipt = None
            if getattr(client, 'simulation_only', False) is True and hasattr(client, 'observe'):
                receipt = client.observe(plan['origin'], result['origin_boot'], result['packet_seq'], plan['dst'], payload)
            expected = {'origin':plan['origin'],'origin_boot':result['origin_boot'],'seq':result['packet_seq'],
                        'dst':plan['dst'],'payload_hex':payload,'observer':plan['dst'],
                        'kind':'destination_received','source':'synthetic_fixture'}
            if (isinstance(receipt,dict) and all(receipt.get(k)==v for k,v in expected.items()) and
                    type(receipt.get('observer_boot')) is int and 1<=receipt['observer_boot']<=0xffffffff):
                journal.record(run_id, 'destination_received', {'phase':packet_phase,'flow_id':'flow_001',
                               'request_id':packet_id,'receipt':receipt})
            else:
                journal.record(run_id, 'destination_unknown', {'phase':packet_phase,'flow_id':'flow_001',
                               'request_id':packet_id,'reason':'not_observed'})
                uncertain = True
        if armed:
            journal.record(run_id, 'restoration_unknown' if restoration_uncertain else 'restoration_restored',
                           {'reason':'unconfirmed'} if restoration_uncertain else {})
        journal.record(run_id, 'finished', {'phase':phase,'outcome':outcome}, state='unknown' if uncertain else outcome,
                       restoration='unknown' if restoration_uncertain else 'restored' if armed else 'not_required')
    return journal.snapshot(run_id)


def unpack_run(run, identity):
    fields = {'site_id','gateway_id','run_id','kind','mode','path','payload_hex','interval_ms','phase_wait_ms','active_duration_ms'}
    allowed = (fields, fields | {'simulation_only'}, fields | {'gap_ms'}, fields | {'gap_ms','simulation_only'})
    if not isinstance(run, dict) or set(run) not in allowed or run['kind'] != 'safe_stage_v1': raise ValueError('invalid stage run')
    if 'simulation_only' in run and run['simulation_only'] is not True: raise ValueError('invalid simulation marker')
    if run['mode'] != 'relay_handover' and 'gap_ms' in run: raise ValueError('unexpected handover timing')
    if run['site_id'] != identity['site_id'] or run['gateway_id'] != identity['gateway_id']: raise ValueError('stage identity mismatch')
    if run['mode'] == 'manual':
        if any(run[k] is not None for k in ('interval_ms','phase_wait_ms','active_duration_ms')): raise ValueError('manual timing must be null')
        plan = {'mode':'manual','path':run['path']}
    elif run['mode'] in ('shortcut','relay_arrival') and isinstance(run['path'],list) and len(run['path']) == 3:
        plan = {'mode':run['mode'],'origin':run['path'][0],'relay':run['path'][1],'dst':run['path'][2],
                **{k:run[k] for k in ('interval_ms','phase_wait_ms','active_duration_ms')}}
    elif run['mode'] == 'relay_handover' and isinstance(run['path'],list) and len(run['path']) == 4 and 'gap_ms' in run:
        plan = {'mode':'relay_handover','origin':run['path'][0],'relay':run['path'][1],
                'backup':run['path'][2],'dst':run['path'][3], 'gap_ms':run['gap_ms'],
                **{k:run[k] for k in ('interval_ms','phase_wait_ms','active_duration_ms')}}
    else: raise ValueError('unsupported stage mode or path')
    return {'plan':plan,'payload_hex':run['payload_hex']}
