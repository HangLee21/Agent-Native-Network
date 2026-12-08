"""Compile user-selected M-072 paths into explicit expected filter phases.

Compilation is pure; it does not claim paths are real or apply any filter.
"""
import re

MAC = re.compile(r'^(?:[0-9a-f]{2}:){5}[0-9a-f]{2}$')


def compile_plan(body, configured):
    if not isinstance(body, dict) or body.get('mode') not in ('manual', 'shortcut', 'relay_arrival', 'relay_handover'):
        raise ValueError('unsupported stage plan')
    mode = body['mode']
    expected = {'mode', 'path'} if mode == 'manual' else {'mode', 'origin', 'relay', 'dst', 'interval_ms', 'phase_wait_ms', 'active_duration_ms'}
    if mode == 'relay_handover': expected |= {'backup','gap_ms'}
    if set(body) != expected: raise ValueError('invalid stage plan fields')
    if mode == 'manual':
        path = body['path']
        if not isinstance(path, list) or not 2 <= len(path) <= 5: raise ValueError('path requires 2..5 nodes')
    else:
        path = [body['origin'], body['relay']] + ([body['backup']] if mode == 'relay_handover' else []) + [body['dst']]
        for field, lo, hi in (('interval_ms', 1000, 60000), ('phase_wait_ms', 1000, 300000),
                              ('active_duration_ms', 5000, 600000)):
            if type(body[field]) is not int or not lo <= body[field] <= hi:
                raise ValueError('invalid ' + field)
        if mode == 'relay_handover' and (type(body['gap_ms']) is not int or not 1000 <= body['gap_ms'] <= 40000):
            raise ValueError('invalid gap_ms')
    if any(not isinstance(n, str) or not MAC.fullmatch(n) or int(n[:2], 16) & 1 or n == '00:00:00:00:00:00' for n in path):
        raise ValueError('invalid node identity')
    if len(set(path)) != len(path) or any(n not in configured for n in path):
        raise ValueError('nodes must be distinct and configured')
    def phase(at_ms, edges, reachable):
        allow = {mac: [] for mac in path}
        for left, right in edges:
            allow[left].append(right); allow[right].append(left)
        return {'at_ms': at_ms, 'expected_allow': {k: sorted(v) for k, v in allow.items()},
                'expected_reachable': reachable}
    if mode == 'manual':
        stages = [phase(0, list(zip(path, path[1:])), True)]
        duration, interval, policy = None, None, 'once'
    else:
        src, relay, dst = path[0], path[1], path[-1]
        chain = [(src, relay), (relay, dst)]
        if mode == 'shortcut':
            stages = [phase(0, chain, True), phase(body['phase_wait_ms'], chain+[(src, dst)], True)]
        elif mode == 'relay_arrival':
            stages = [phase(0, [], False), phase(body['phase_wait_ms'], chain, True)]
        else:
            backup = path[2]
            stages = [phase(0, chain, True), phase(body['phase_wait_ms'], [], False),
                      phase(body['phase_wait_ms']+body['gap_ms'], [(src,backup),(backup,dst)], True)]
        duration = body['phase_wait_ms'] + body['active_duration_ms'] + (body['gap_ms'] if mode == 'relay_handover' else 0)
        interval, policy = body['interval_ms'], 'periodic'
    return {'mode': mode, 'nodes': list(path), 'origin': path[0], 'dst': path[-1], 'phases': stages,
            'duration_ms': duration, 'interval_ms': interval, 'send_policy': policy,
            'path_semantics': 'expected_allowed_edges_only', 'remote_phase_barrier': False}
