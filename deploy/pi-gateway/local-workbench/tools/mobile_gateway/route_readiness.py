"""Conservative matching of one board's route events; this module does no I/O."""


def observe_route(records, *, source, source_boot, destination, path, barrier_ms,
                  sampled_ms, coverage_complete, max_age_ms=2000):
    """Return recent positive observations, never a claim of delivery or readiness.

    `coverage_complete` is True or None (unknown), never evidence of RF completeness.
    The caller must reject known journal corruption, gaps or changing session.
    The caller must obtain authenticated board identity and a current same-board
    monotonic sample, and handle deadline, filtering, leases and cancellation.
    """
    def uint(x): return type(x) is int and 0 <= x <= 9007199254740991
    if (not isinstance(records,list) or len(records)>4096 or not isinstance(source,str) or
        not isinstance(destination,str) or not isinstance(path,list) or len(path)<2 or
        any(not isinstance(x,str) for x in path) or path[0]!=source or path[-1]!=destination or
        not uint(source_boot) or source_boot==0 or not uint(barrier_ms) or
        not uint(sampled_ms) or sampled_ms<barrier_ms or not uint(max_age_ms) or
        coverage_complete is not True and coverage_complete is not None):
        return {'state':'unknown','reason':'invalid_or_incomplete_evidence'}
    requests={}; selected=None; previous=barrier_ms
    for event in records:
        if not isinstance(event,dict):
            return {'state':'unknown','reason':'invalid_event'}
        t=event.get('monotonic_ms')
        if not uint(t): return {'state':'unknown','reason':'invalid_event_time'}
        if t<=barrier_ms: return {'state':'unknown','reason':'event_not_after_barrier'}
        if t<previous: return {'state':'unknown','reason':'event_order_unknown'}
        if t>sampled_ms: return {'state':'unknown','reason':'event_after_sample'}
        previous=t
        if (event.get('node_id')!=source or event.get('boot_id')!=source_boot or
            event.get('origin')!=source or event.get('origin_boot')!=source_boot or
            event.get('dst')!=destination):
            continue
        kind=event.get('event'); request=event.get('request')
        if kind=='route_request' and uint(request) and request>0:
            requests[request]=t
        elif kind=='route_selected' and uint(request) and request in requests:
            if t>=requests[request] and event.get('path')==path:
                selected={'request':request,'request_at_ms':requests[request],'selected_at_ms':t,'path':list(path)}
        elif kind in ('route_no_route','route_invalidated','delivery_unknown','route_drop'):
            # Later source evidence of route trouble makes this positive observation stale.
            if selected is not None: selected=None
            if uint(request): requests.pop(request,None)
    if selected is None: return {'state':'unknown','reason':'no_matching_selection'}
    if sampled_ms-selected['selected_at_ms']>max_age_ms:
        return {'state':'unknown','reason':'selection_stale'}
    return {'state':'route_selected_observed','coverage':'complete' if coverage_complete is True else 'unknown',**selected}


def observe_reply(reply, *, source, source_boot, destination, path, barrier_ms,
                  sampled_ms, session=None, max_age_ms=2000):
    """Interpret E1-039 route_events; positive result retains unknown coverage."""
    if (not isinstance(reply,dict) or reply.get('cmd')!='route_events' or
        reply.get('observer')!=source or type(reply.get('boot_id')) is not int or
        reply['boot_id']!=source_boot or reply.get('dst')!=destination or
        type(reply.get('after_ms')) is not int or reply['after_ms']!=barrier_ms or
        not isinstance(reply.get('session'),str) or not reply['session'] or
        (session is not None and reply['session']!=session) or
        reply.get('partial_or_invalid') is not False or reply.get('ordinal_gap') is not False or
        reply.get('coverage')!='unknown' or not isinstance(reply.get('events'),list) or
        len(reply['events'])>32):
        return {'state':'unknown','reason':'invalid_journal_response'}
    rows=[]; previous=None
    for row in reply['events']:
        if (not isinstance(row,dict) or row.get('type')!='event' or row.get('session')!=reply['session'] or
            type(row.get('ordinal')) is not int or row['ordinal']<1 or
            (previous is not None and row['ordinal']<=previous) or not isinstance(row.get('event'),dict)):
            return {'state':'unknown','reason':'invalid_journal_event'}
        previous=row['ordinal']; rows.append(row['event'])
    result=observe_route(rows,source=source,source_boot=source_boot,destination=destination,path=path,
                         barrier_ms=barrier_ms,sampled_ms=sampled_ms,coverage_complete=None,max_age_ms=max_age_ms)
    result['session']=reply['session']
    return result


def observe_packet_attempt(records, *, source, source_boot, destination, seq, barrier_ms):
    """Interpret positive per-packet route events without deriving delivery."""
    def uint(x): return type(x) is int and 0 < x <= 0xffffffff
    if not isinstance(records,list) or len(records)>4096 or not uint(source_boot) or not uint(seq) or type(barrier_ms) is not int or barrier_ms<0:
        return {'state':'unknown'}
    last=barrier_ms
    for event in records:
        if not isinstance(event,dict) or type(event.get('monotonic_ms')) is not int:
            return {'state':'unknown'}
        now=event['monotonic_ms']
        if now<=barrier_ms or now<last:return {'state':'unknown'}
        last=now
        if (event.get('node_id')!=source or event.get('boot_id')!=source_boot or
            event.get('origin')!=source or event.get('origin_boot')!=source_boot or
            event.get('dst')!=destination or event.get('seq')!=seq):continue
        req=event.get('request')
        if not uint(req):continue
        if event.get('event')=='route_no_route' and event.get('reason')==3:
            return {'state':'route_discovery_failed','request':req,'board_at_ms':now,'delivery':'unknown'}
    return {'state':'unknown'}


def observe_packet_reply(reply, *, source, source_boot, destination, seq, barrier_ms, session=None):
    """Interpret E1 route_packet_events while retaining unknown journal coverage."""
    if (not isinstance(reply,dict) or reply.get('cmd')!='route_packet_events' or
        reply.get('observer')!=source or type(reply.get('boot_id')) is not int or reply['boot_id']!=source_boot or
        reply.get('dst')!=destination or type(reply.get('seq')) is not int or reply['seq']!=seq or
        type(reply.get('after_ms')) is not int or reply['after_ms']!=barrier_ms or
        not isinstance(reply.get('session'),str) or not reply['session'] or
        (session is not None and reply['session']!=session) or
        reply.get('partial_or_invalid') is not False or reply.get('ordinal_gap') is not False or
        reply.get('coverage')!='unknown' or not isinstance(reply.get('events'),list) or len(reply['events'])>32):
        return {'state':'unknown','reason':'invalid_journal_response'}
    rows=[]; previous=None
    for row in reply['events']:
        if (not isinstance(row,dict) or row.get('type')!='event' or row.get('session')!=reply['session'] or
            type(row.get('ordinal')) is not int or row['ordinal']<1 or
            (previous is not None and row['ordinal']<=previous) or not isinstance(row.get('event'),dict)):
            return {'state':'unknown','reason':'invalid_journal_event'}
        previous=row['ordinal'];rows.append(row['event'])
    result=observe_packet_attempt(rows,source=source,source_boot=source_boot,destination=destination,seq=seq,barrier_ms=barrier_ms)
    result.update(session=reply['session'],coverage='unknown')
    return result
