"""Constrained Tailscale control: configured aliases, fixed remote command, JSON stdin."""
import json
import errno
from pathlib import Path
import re
import subprocess
import time
import uuid

MAC = re.compile(r'^(?:[0-9a-f]{2}:){5}[0-9a-f]{2}$')
ALIAS = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$')
REQUEST = re.compile(r'^[A-Za-z0-9_-]{8,64}$')
REMOTE_COMMAND = 'python3 ~/eora/tailnet_control.py'
ALLOWED = frozenset(('info', 'send', 'send_manual', 'link_filter', 'field_records', 'field_status', 'cached_records', 'cached_find', 'neighbors', 'route_events', 'route_packet_events'))

class TailnetError(RuntimeError):
    pass

class TailnetTransientError(TailnetError):
    """Known transient transport failure; callers may retry read-only operations."""
    pass

class TailnetClient:
    def __init__(self, path, *, runner=None, timeout=12):
        self.path = Path(path)
        self.runner = runner or subprocess.run
        self.timeout = timeout
        try:
            raw = json.loads(self.path.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError, UnicodeError) as exc:
            raise TailnetError('tailnet mapping unavailable or invalid') from exc
        if not isinstance(raw,dict) or raw.get('schema') != 'network.tailnet.v1' or not isinstance(raw.get('nodes'),dict):
            raise TailnetError('invalid tailnet mapping schema')
        self.nodes = {}
        aliases = set()
        for mac, alias in raw['nodes'].items():
            if (not isinstance(mac,str) or not MAC.fullmatch(mac.lower()) or
                    int(mac[:2],16) & 1 or mac.lower()=='00:00:00:00:00:00' or
                    not isinstance(alias,str) or not ALIAS.fullmatch(alias)):
                raise TailnetError('invalid MAC or SSH alias in tailnet mapping')
            mac=mac.lower()
            if mac in self.nodes or alias.lower() in aliases:
                raise TailnetError('duplicate MAC or SSH alias in tailnet mapping')
            self.nodes[mac]=alias; aliases.add(alias.lower())
        if len(self.nodes)>32:
            raise TailnetError('too many configured tailnet nodes')

    def call(self, mac, cmd, args, request_id, *, timeout=None):
        if not isinstance(mac,str) or mac.lower() not in self.nodes:
            raise TailnetError('node is not in local tailnet mapping')
        mac=mac.lower()
        if cmd not in ALLOWED or not isinstance(args,dict) or not isinstance(request_id,str) or not REQUEST.fullmatch(request_id):
            raise TailnetError('invalid control request')
        wire=json.dumps({'request_id':request_id,'expected_mac':mac,'cmd':cmd,'args':args},separators=(',',':'),ensure_ascii=True).encode()+b'\n'
        if len(wire)>8192:
            raise TailnetError('control request exceeds limit')
        argv=['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','-o','StrictHostKeyChecking=yes',
              '-o','ClearAllForwardings=yes','-o','PermitLocalCommand=no','--',self.nodes[mac],REMOTE_COMMAND]
        try:
            result=self.runner(argv,input=wire,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                               timeout=self.timeout if timeout is None else timeout,check=False)
        except subprocess.TimeoutExpired as exc:
            raise TailnetTransientError('tailnet request outcome unknown; no automatic retry') from exc
        except OSError as exc:
            transient_errnos={errno.ETIMEDOUT,errno.ECONNRESET,errno.ECONNREFUSED,errno.ECONNABORTED,
                              errno.ENETUNREACH,errno.EHOSTUNREACH,errno.ENETDOWN}
            transient_windows={10050,10051,10053,10054,10060,10061,10065}
            kind=TailnetTransientError if exc.errno in transient_errnos or getattr(exc,'winerror',None) in transient_windows else TailnetError
            raise kind('tailnet request outcome unknown; no automatic retry') from exc
        if result.returncode != 0:
            stderr=getattr(result,'stderr',b'') or b''
            if isinstance(stderr,bytes): stderr=stderr.decode('utf-8',errors='replace')
            message=stderr.lower() if isinstance(stderr,str) else ''
            transient=('connection timed out','connection reset by peer','connection refused',
                       'no route to host','network is unreachable','connection closed by ')
            permanent=('permission denied','host key verification failed','remote host identification has changed')
            kind=TailnetTransientError if result.returncode==255 and any(x in message for x in transient) and not any(x in message for x in permanent) else TailnetError
            raise kind('tailnet request failed or outcome unknown; no automatic retry')
        if len(result.stdout)>131072:
            raise TailnetError('invalid tailnet reply; outcome unknown')
        try:
            value=json.loads(result.stdout.decode('utf-8'))
        except (ValueError,UnicodeError):
            raise TailnetError('invalid tailnet reply; outcome unknown') from None
        if not isinstance(value,dict) or type(value.get('ok')) is not bool:
            raise TailnetError('invalid tailnet reply; outcome unknown')
        if not value['ok']:
            reason=value.get('error')
            # Remote errors are not shell input and are limited before presentation.
            raise TailnetError(('remote rejected: '+reason[:200]) if isinstance(reason,str) else 'remote rejected')
        reply=value.get('reply')
        identity_reply = reply.get('readback') if isinstance(reply,dict) and cmd=='link_filter' and args.get('clear') is True else reply
        if cmd in ('route_events','route_packet_events'):
            if (not isinstance(reply,dict) or str(reply.get('observer','')).lower()!=mac or
                    reply.get('cmd')!=cmd or type(reply.get('boot_id')) is not int or
                    type(args.get('boot_id')) is not int or reply['boot_id']!=args['boot_id'] or
                    type(reply.get('after_ms')) is not int or type(args.get('after_ms')) is not int or
                    reply['after_ms']!=args['after_ms'] or not isinstance(args.get('dst'),str) or
                    str(reply.get('dst','')).lower()!=args['dst'].lower() or
                    (cmd=='route_packet_events' and (type(args.get('seq')) is not int or
                     type(reply.get('seq')) is not int or reply['seq']!=args['seq']))):
                raise TailnetError('remote board identity missing or mismatched; outcome unknown')
            return reply
        if cmd in ('cached_records','cached_find'):
            if (not isinstance(reply,dict) or str(reply.get('observer','')).lower()!=mac or
                    str(reply.get('node_id','')).lower()!=mac or reply.get('cmd')!=cmd or
                    reply.get('ok') is not True or reply.get('boot_id')!=args.get('boot_id') or reply.get('source')!='reader_cache'):
                raise TailnetError('remote board identity missing or mismatched; outcome unknown')
            return reply
        if (not isinstance(reply,dict) or not isinstance(identity_reply,dict) or
                str(identity_reply.get('node_id','')).lower()!=mac or
                identity_reply.get('ok') is not True or
                identity_reply.get('cmd') != ('info' if cmd=='link_filter' and args.get('clear') is True else 'send' if cmd=='send_manual' else cmd) or
                (cmd=='link_filter' and args.get('clear') is True and
                 (reply.get('restored') is not True or identity_reply.get('link_filter_enabled') is not False))):
            raise TailnetError('remote board identity missing or mismatched; outcome unknown')
        return reply


def receipt_cursor(client, mac, *, budget_s=30, max_calls=10, stop_event=None, diagnostics=None):
    """Find a pre-send cursor from board rows; status counters are hints only."""
    diag = diagnostics if diagnostics is not None else {}
    diag.update(reason=None, stage=None, attempts=0, retries=0, remote_code=None)
    end=time.monotonic()+budget_s
    def failed(reason, stage, remote_code=None):
        diag.update(reason=reason, stage=stage, remote_code=remote_code)
        return None
    def read(cmd,args):
        # Only read-only calls are retried, serially per observer. The shared
        # deadline includes status, backoff and record pages.
        for attempt in range(3):
            remaining=end-time.monotonic()
            if stop_event is not None and stop_event.is_set():
                failed('cancelled',cmd); return None
            if remaining<=0:
                failed('budget_exhausted',cmd); return None
            diag['attempts']+=1
            try:
                value=client.call(mac,cmd,args,uuid.uuid4().hex,timeout=min(12,remaining))
                diag.update(reason=None,stage=None,remote_code=None)
                return value
            except TailnetError as exc:
                if cmd=='field_status' and str(exc)=='remote rejected: invalid_or_unsupported_command':
                    return False
                message=str(exc)
                # board_reply_unverified also covers a wrong board identity in
                # the current E1 contract. It must never be retried as transient.
                safe_codes={'board_result_unknown','reader_unavailable_or_response_unknown'}
                ambiguous_codes={'board_reply_unverified','board_identity_unverified'}
                prefix='remote rejected: '
                remote=message[len(prefix):] if message.startswith(prefix) else None
                # Preserve only a bounded symbolic code; never echo arbitrary remote text.
                known=remote if isinstance(remote,str) and re.fullmatch(r'[a-z][a-z0-9_]{0,63}',remote) else None
                retryable=isinstance(exc,TailnetTransientError) or remote in safe_codes
                if not retryable:
                    code=('identity_mismatch' if 'identity missing or mismatched' in message else
                          remote if remote in ambiguous_codes else
                          'remote_rejected' if message.startswith(prefix) else
                          'invalid_reply' if 'invalid tailnet reply' in message else 'read_error')
                    failed(code,cmd,known); return None
                failed('read_transient_exhausted',cmd,known)
            except (OSError,ValueError):
                failed('read_error',cmd); return None
            if attempt<2:
                remaining=end-time.monotonic()
                if remaining<=0: break
                delay=min(.5*(attempt+1),remaining)
                if stop_event is not None:
                    # PreflightStop exposes is_set only; poll to allow stop.
                    until=time.monotonic()+delay
                    while time.monotonic()<until and not stop_event.is_set():
                        time.sleep(min(.1,max(0,until-time.monotonic())))
                else:
                    time.sleep(delay)
                diag['retries']+=1
        return None
    status=read('field_status',{})
    if status is None: return None
    if status is False: status=None
    diag.update(reason=None,stage=None)
    limit=9007199254740991
    status_boot=None; hint=0; evidence=False
    if isinstance(status,dict):
        status_boot=status.get('boot_id')
        if type(status_boot) is not int or not 1<=status_boot<=0xffffffff: return failed('status_boot_invalid','field_status')
        names=('source_admitted','source_submitted','destination_received','relay_received','relay_submitted')
        totals=[status.get(k) for k in names]
        if all(type(x) is int and 0<=x<=limit for x in totals):
            hint=min(limit,sum(totals)); evidence=hint>0
        for key in ('latest_cursor','latest_record_cursor'):
            v=status.get(key)
            if type(v) is int and 0<=v<=limit:
                hint=max(hint,v); evidence=evidence or v>0
        overwritten=status.get('record_overwritten')
        if type(overwritten) is int and overwritten>0: evidence=True
    # An optimistic probe is never itself a cursor. On empty, retry from zero.
    probe=max(0,hint-8); boot=None; low=0; stride=64; upper=None; observed=False
    for _ in range(max_calls):
        remaining=end-time.monotonic()
        if remaining<=0 or (stop_event is not None and stop_event.is_set()): break
        page=read('field_records',{'after':probe,'limit':8})
        if page is None:
            # Do not turn a later identity/shape/rejection error into a
            # seemingly usable approximate cursor from an earlier page.
            if diag['reason'] not in ('read_transient_exhausted','budget_exhausted','cancelled'): return None
            break
        if not isinstance(page,dict): return failed('records_reply_invalid','field_records')
        current=page.get('boot_id'); rows=page.get('records'); after=page.get('after')
        if type(current) is int and ((status_boot is not None and current!=status_boot) or (boot is not None and boot!=current)):
            return failed('board_boot_mismatch','field_records')
        if (type(current) is not int or not 1<=current<=0xffffffff or
            not isinstance(rows,list) or len(rows)>8 or type(after) is not int or not probe<=after<=limit):
            return failed('records_identity_or_shape_invalid','field_records')
        last=probe
        for row in rows:
            if not isinstance(row,dict) or type(row.get('cursor')) is not int or not last<row['cursor']<=after: return failed('records_cursor_invalid','field_records')
            last=row['cursor']
        if last!=after: return failed('records_cursor_invalid','field_records')
        boot=current
        if rows:
            first_page=not observed
            low=after; observed=True
            # A short page exhausted the ring at the time it was read.
            if len(rows)<8:
                return dict(boot_id=boot,cursor=low,exact=True,method='field_records')
            if first_page and hint:
                probe=low
            elif upper is None:
                probe=min(limit,low+stride); stride=min(stride*2,limit-low)
            else:
                if low>=upper: upper=None; probe=min(limit,low+stride)
                else: probe=(low+upper)//2
        elif not observed:
            if probe!=0: probe=0; continue
            if evidence: return failed('records_missing_despite_status','field_records')
            return dict(boot_id=boot,cursor=0,exact=True,method='field_records')
        elif probe==low:
            return dict(boot_id=boot,cursor=low,exact=True,method='field_records')
        else:
            upper=probe
            probe=low if upper-low<=1 else (low+upper)//2
    if observed: return dict(boot_id=boot,cursor=low,exact=False,method='field_records')
    return failed(diag['reason'] or ('cancelled' if stop_event is not None and stop_event.is_set() else 'cursor_unavailable'),diag['stage'] or 'field_records',diag['remote_code'])
