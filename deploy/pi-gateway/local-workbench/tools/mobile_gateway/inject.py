"""Explicit business injection: local UART or LoRa gateway downlink. No autostart."""
import hashlib
from contextlib import contextmanager
import json
import re
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from urllib.parse import urlsplit
from .tailnet import TailnetClient, TailnetError
from .control_guard import ControlGuard, ControlBusy

MAC = re.compile(r'^(?:[0-9a-f]{2}:){5}[0-9a-f]{2}$')
REQUEST = re.compile(r'^[A-Za-z0-9_-]{8,64}$')
LOOPBACK = ('127.0.0.1', 'localhost', '[::1]')


class InjectError(RuntimeError):
    code = 'INJECT_DEVICE_ERROR'


class InjectNotConfigured(InjectError):
    code = 'INJECT_NOT_CONFIGURED'


class InjectInvalid(InjectError):
    code = 'INJECT_INVALID'


class InjectCancelled(InjectError):
    code = 'INJECT_CANCELLED'


def _edge(port, node_id):
    from tools.mid_edge.client import Edge
    return Edge(port, node_id, baudrate=460800)


def _http_json(url, body, timeout=8):
    request = urllib.request.Request(url, data=json.dumps(body).encode('utf-8'), method='POST',
                                     headers={'Content-Type': 'application/json'})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=timeout) as response:
        return json.loads(response.read())


def _http_get_json(url, timeout=0.4):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(url, timeout=timeout) as response:
        return json.loads(response.read())


class SerialInjector:
    """Configured UART ports or a loopback LoRa gateway. Nothing opens until send()."""

    def __init__(self, config_path=None, edge_factory=None, max_payload_bytes=124, requester=None, status_reader=None, tailnet_factory=None):
        self.config_path = Path(config_path) if config_path else Path('data/inject.json')
        self.edge_factory = edge_factory or _edge
        self.requester = requester or _http_json
        self.status_reader = status_reader if status_reader is not None else (_http_get_json if requester is None else None)
        self.max_payload_bytes = int(max_payload_bytes)
        self.lock = threading.Lock()
        self.receipt_lock = threading.Lock()
        self.last = None
        self.last_error = None
        self.tailnet_factory = tailnet_factory or TailnetClient
        self.mobility_owner = None
        self.mobility_guard = None
        self.source_locks = {}

    @contextmanager
    def _access(self, owner, origin, parallel):
        if not parallel:
            with self.lock:
                yield
            return
        with self.lock:
            if owner is None or self.mobility_owner != owner:
                raise InjectError('devices are busy with a mobility run')
            source_lock = self.source_locks.setdefault(origin, threading.Lock())
        with source_lock:
            with self.lock:
                if self.mobility_owner != owner:
                    raise InjectError('mobility ownership changed')
            yield

    def reserve_mobility(self, run_id):
        # Drain any in-flight UART-based receipt read before reserving script devices.
        with self.receipt_lock:
            with self.lock:
                if self.mobility_owner is not None:
                    raise InjectError('devices are busy with a mobility run')
                guard = ControlGuard(self.config_path.parent)
                try: guard.acquire()
                except ControlBusy as exc: raise InjectError(str(exc)) from exc
                self.mobility_guard = guard
                self.mobility_owner = run_id

    def release_mobility(self, run_id):
        with self.lock:
            if self.mobility_owner == run_id:
                if self.mobility_guard is None: raise InjectError('control guard missing')
                try: self.mobility_guard.release()
                except ControlBusy as exc: raise InjectError(str(exc)) from exc
                self.mobility_guard = None
                self.mobility_owner = None

    def config(self):
        empty = dict(schema='network.inject.v1', transport='uart', ports={}, lora_base='http://127.0.0.1:8780',
                     max_payload_bytes=self.max_payload_bytes)
        if not self.config_path.exists():
            return empty
        raw = json.loads(self.config_path.read_text(encoding='utf-8'))
        if not isinstance(raw, dict) or raw.get('schema') not in ('network.inject.v1', 'network.inject.v2'):
            raise InjectInvalid('inject config must be network.inject.v1/v2')
        transport = raw.get('transport', 'uart')
        if transport not in ('uart', 'lora', 'tailscale'):
            raise InjectInvalid('transport must be uart, lora or tailscale')
        if transport != 'tailscale':
            raise InjectInvalid('Pi local workbench only supports configured Tailscale control')
        lora_base = str(raw.get('lora_base', 'http://127.0.0.1:8780')).rstrip('/')
        if transport == 'lora':
            parsed = urlsplit(lora_base)
            if parsed.scheme != 'http' or parsed.hostname not in LOOPBACK or not parsed.port or not 1024 <= parsed.port <= 65535 or parsed.path not in ('', '/') or parsed.query or parsed.fragment:
                raise InjectInvalid('lora_base must be a loopback http URL with an explicit 1024..65535 port')
        ports = raw.get('ports', {})
        if not isinstance(ports, dict):
            raise InjectInvalid('inject config ports must be an object')
        clean = {}
        for node, port in ports.items():
            if not isinstance(node, str) or not MAC.fullmatch(node.lower()):
                raise InjectInvalid('inject config node must be a canonical MAC')
            if not isinstance(port, str) or not port:
                raise InjectInvalid('inject config port must be a non-empty string')
            clean[node.lower()] = port
        limit = raw.get('max_payload_bytes', self.max_payload_bytes)
        if type(limit) is not int or not 1 <= limit <= 154:
            raise InjectInvalid('max_payload_bytes must be 1..154')
        if transport == 'lora' and limit > 124:
            raise InjectInvalid('LoRa LRC3 single-frame payload limit is 124 bytes')
        tailnet_path = raw.get('tailnet_config')
        if tailnet_path is not None and (not isinstance(tailnet_path,str) or not tailnet_path):
            raise InjectInvalid('tailnet_config must be a local file path')
        tailnet_path = Path(tailnet_path) if tailnet_path else self.config_path.parent / 'tailnet-control.json'
        return dict(schema='network.inject.v2', transport=transport, ports=clean,
                    lora_base=lora_base, max_payload_bytes=limit, tailnet_config=str(tailnet_path))

    def status(self):
        try:
            value = self.config()
            nodes=[]
            if value['transport'] == 'tailscale':
                nodes=sorted(self.tailnet_factory(value['tailnet_config']).nodes)
            configured = bool(value['ports']) if value['transport'] == 'uart' else bool(nodes) if value['transport'] == 'tailscale' else bool(value['lora_base'])
            return dict(schema='network.inject.v2', configured=configured,
                        ports=sorted(value['ports']) if value['transport'] == 'uart' else nodes,
                        max_payload_bytes=value['max_payload_bytes'], transport=value['transport'],
                        lora_base=value['lora_base'] if value['transport'] == 'lora' else None,
                        firmware_change_required=value['transport'] == 'lora', busy=self.mobility_owner is not None or ControlGuard(self.config_path.parent).busy(),
                        last=self.last, last_error=self.last_error)
        except (OSError, ValueError, InjectInvalid, TailnetError) as exc:
            return dict(schema='network.inject.v2', configured=False, ports=[],
                        max_payload_bytes=self.max_payload_bytes, transport='uart',
                        lora_base=None, firmware_change_required=False,
                        last=self.last, last_error=str(exc))

    def send(self, origin, dst, payload_hex, request_id, *, _owner=None, _cancel_event=None, _deadline=None, _parallel=False, _on_dispatch=None):
        if _owner is not None:
            return self._send_impl(origin,dst,payload_hex,request_id,_owner=_owner,_cancel_event=_cancel_event,
                                   _deadline=_deadline,_parallel=_parallel,_on_dispatch=_on_dispatch)
        guard = ControlGuard(self.config_path.parent)
        try: guard.acquire()
        except ControlBusy as exc: raise InjectError(str(exc)) from exc
        dispatched = False
        def mark_dispatch():
            nonlocal dispatched
            dispatched = True
            if _on_dispatch is not None: _on_dispatch()
        try:
            result = self._send_impl(origin,dst,payload_hex,request_id,_owner=None,_cancel_event=_cancel_event,
                                     _deadline=_deadline,_parallel=_parallel,_on_dispatch=mark_dispatch)
        except BaseException:
            if not dispatched:
                try: guard.release()
                except ControlBusy: pass
            raise
        try: guard.release()
        except ControlBusy as exc: raise InjectError(str(exc)) from exc
        return result

    def _send_impl(self, origin, dst, payload_hex, request_id, *, _owner=None, _cancel_event=None, _deadline=None, _parallel=False, _on_dispatch=None):
        if not isinstance(origin, str) or not MAC.fullmatch(origin.lower()):
            raise InjectInvalid('origin must be a canonical MAC')
        if not isinstance(dst, str) or not MAC.fullmatch(dst.lower()):
            raise InjectInvalid('dst must be a canonical MAC')
        origin, dst = origin.lower(), dst.lower()
        if origin == dst:
            raise InjectInvalid('origin and dst must differ')
        if not isinstance(request_id, str) or not REQUEST.fullmatch(request_id):
            raise InjectInvalid('request_id must have 8..64 ASCII letters/digits/_/-')
        if not isinstance(payload_hex, str) or len(payload_hex) % 2 or not re.fullmatch(r'[0-9a-fA-F]*', payload_hex):
            raise InjectInvalid('payload_hex must contain complete bytes')
        raw = bytes.fromhex(payload_hex)
        if not raw:
            raise InjectInvalid('payload must not be empty')
        digest = hashlib.sha256(raw).hexdigest()
        with self._access(_owner, origin, _parallel):
            if self.mobility_owner is not None and self.mobility_owner != _owner:
                raise InjectError('devices are busy with a mobility run')
            value = self.config()
            if len(raw) > value['max_payload_bytes']:
                raise InjectInvalid('payload exceeds ' + str(value['max_payload_bytes']) + ' bytes')
            if value['transport'] == 'lora':
                return self._send_lora(value, origin, dst, payload_hex, raw, digest, request_id)
            if value['transport'] == 'tailscale':
                try:
                    started=time.monotonic()
                    client=self.tailnet_factory(value['tailnet_config'])
                    if origin not in client.nodes:
                        raise InjectNotConfigured('source is not in local tailnet mapping')
                    if dst not in client.nodes:
                        raise InjectNotConfigured('destination is not in local tailnet mapping')
                    preflight_ms=None
                    if _owner is not None:
                        preflight_started=time.monotonic()
                        try:
                            info=client.call(origin,'info',{},uuid.uuid4().hex,timeout=12)
                        except TailnetError as exc:
                            self.last_error='tailnet preflight failed; no send'
                            raise InjectError(self.last_error) from exc
                        capability=info.get('tailnet_control')
                        if (not isinstance(capability,dict) or capability.get('lease_state')!='active' or
                                capability.get('lease_id')!=_owner):
                            raise TailnetError('node filter lease is busy or recovering; no send')
                        preflight_ms=int((time.monotonic()-preflight_started)*1000)
                    if _cancel_event is not None and _cancel_event.is_set():
                        raise InjectCancelled('stopped before device send')
                    if _deadline is not None and time.monotonic() >= _deadline:
                        raise InjectCancelled('phase elapsed before device send')
                    send_started=time.monotonic()
                    cmd='send' if _owner is not None else 'send_manual'
                    if _on_dispatch is not None: _on_dispatch()
                    reply=client.call(origin,cmd,{'dst':dst,'payload_hex':raw.hex()},request_id,timeout=12)
                    send_ms=int((time.monotonic()-send_started)*1000)
                    seq, boot = reply.get('packet_seq'), reply.get('origin_boot')
                    if (reply.get('ok') is not True or reply.get('cmd') != 'send' or
                            str(reply.get('origin','')).lower() != origin or str(reply.get('dst','')).lower() != dst or
                            any(type(v) is not int or not 1 <= v <= 0xffffffff for v in (seq,boot))):
                        raise TailnetError('invalid board send identity; outcome unknown')
                    result=dict(accepted=True, delivery_status='destination_unconfirmed', origin=origin, dst=dst,
                                seq=seq, origin_boot=boot, admission_state='accepted_pending_events',
                                payload_sha256=digest, request_id=request_id, transport='tailscale', records=[],
                                receipt_start=None, receipt_strategy='cache_or_legacy_after_send' if _owner is None else None,
                                timing_ms={'source_preflight':preflight_ms,'source_send':send_ms,
                                           'synchronous_total':int((time.monotonic()-started)*1000)})
                    self.last=dict(request_id=request_id,origin=origin,dst=dst,payload_bytes=len(raw),
                                   sent_at=int(time.time()*1000),result=result)
                    self.last_error=None
                    return result
                except TailnetError as exc:
                    self.last_error=('source controller does not support send_manual; upgrade required; no send'
                                     if _owner is None and str(exc)=='remote rejected: invalid_or_unsupported_command' else str(exc))
                    raise InjectError(self.last_error) from exc
            port = value['ports'].get(origin)
            if not port:
                raise InjectNotConfigured('no UART port configured for source ' + origin)
            edge = None
            try:
                edge = self.edge_factory(port, origin)
                info = edge.identify()
                result = edge.send(dst, raw, timeout=8)
                records = []
                try:
                    if hasattr(edge, 'command'):
                        time.sleep(0.4)
                        reply = edge.command('field_records', timeout=5, after=0, limit=8)
                        if isinstance(reply, dict) and isinstance(reply.get('records'), list):
                            records = [row for row in reply['records'] if isinstance(row, dict)]
                except Exception:
                    records = []
                self.last = dict(request_id=request_id, origin=origin, dst=dst, payload_bytes=len(raw),
                                 sent_at=int(time.time() * 1000), result=result)
                self.last_error = None
                return dict(result, request_id=request_id, firmware=info.get('build_id'),
                            firmware_api=info.get('field_api'), payload_sha256=digest, records=records)
            except InjectError:
                raise
            except Exception as exc:
                self.last_error = str(exc)
                if 'outcome unknown' in str(exc) or isinstance(exc, TimeoutError):
                    raise InjectError('device outcome unknown; no automatic resend') from exc
                raise InjectError(str(exc)) from exc
            finally:
                if edge is not None:
                    try:
                        edge.close()
                    except Exception:
                        pass

    def _send_lora(self, value, origin, dst, payload_hex, raw, digest, request_id):
        url = value['lora_base'] + '/api/v1/lora/command'
        body = dict(target=origin, dst=dst, payload_hex=payload_hex, operation='send', ttl_ms=30000)
        try:
            reply = self.requester(url, body)
        except urllib.error.HTTPError as exc:
            try:
                error_body = exc.read(65537)
                detail = json.loads(error_body.decode('utf-8')) if len(error_body) <= 65536 else None
                reason = detail.get('error') if isinstance(detail, dict) else None
                reason = reason.strip()[:400] if isinstance(reason, str) and reason.strip() else None
            except (OSError, ValueError, UnicodeError):
                reason = None
            finally:
                exc.close()
            self.last_error = reason or ('HTTP ' + str(exc.code) + ' without a valid gateway error')
            prefix = 'LoRa gateway rejected the command: ' if 400 <= exc.code < 500 else 'LoRa gateway HTTP ' + str(exc.code) + ': '
            raise InjectError(prefix + self.last_error) from exc
        except (OSError, ValueError, urllib.error.URLError) as exc:
            self.last_error = str(exc)
            raise InjectError('LoRa gateway unavailable: ' + str(exc)) from exc
        if not isinstance(reply, dict) or reply.get('ok') is not True or not isinstance(reply.get('command'), dict):
            self.last_error = str(reply)[:400] if isinstance(reply, dict) else 'invalid gateway response'
            raise InjectError('LoRa gateway rejected the command: ' + self.last_error)
        command = reply['command']
        state = command.get('state', 'sent')
        if state not in ('sent', 'accepted', 'executed'):
            self.last_error = state
            raise InjectError('LoRa gateway reported ' + str(state))
        # TX_ACK is asynchronous to the HTTP submission. Observe a bounded interval,
        # without retransmitting; a missing reply remains unknown rather than success.
        command_id = command.get('cmd_id')
        gateway_status, gateway_error = 'unknown', None
        if self.status_reader is not None and isinstance(command_id, str):
            gateway_status = 'pending'
            deadline = time.monotonic() + 1.5
            while time.monotonic() < deadline:
                try:
                    snapshot = self.status_reader(value['lora_base'] + '/api/v1/lora/commands')
                    entries = snapshot.get('commands', []) if isinstance(snapshot, dict) else []
                    found = next((x for x in entries if isinstance(x, dict) and x.get('cmd_id') == command_id), None)
                    if found and found.get('gateway_tx_status') == 'rejected':
                        reason = found.get('gateway_tx_error')
                        reason = reason if isinstance(reason, str) and re.fullmatch(r'[A-Z_]{1,40}', reason) else 'UNKNOWN'
                        gateway_status, gateway_error = 'rejected', reason
                        break
                    if found and found.get('gateway_tx_status') == 'accepted':
                        gateway_status = 'accepted'
                        break
                except (OSError, ValueError, urllib.error.URLError):
                    gateway_status = 'unknown'
                    break
                time.sleep(0.1)
        # A gateway submission or TX_ACK is not a node acknowledgement.
        result = dict(accepted=state in ('accepted', 'executed'), delivery_status='lora_' + state, origin=origin, dst=dst,
                      seq=int(command.get('packet_seq') or 0), origin_boot=int(command.get('target_boot') or 0),
                      command_id=command_id, state=state, payload_sha256=digest,
                      gateway_tx_status=gateway_status, gateway_tx_error=gateway_error)
        self.last = dict(request_id=request_id, origin=origin, dst=dst, payload_bytes=len(raw),
                         sent_at=int(time.time() * 1000), result=result)
        self.last_error = 'gateway TX_ACK: ' + gateway_error if gateway_error else None
        return dict(result, request_id=request_id, transport='lora', records=[])
