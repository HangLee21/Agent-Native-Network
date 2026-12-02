"""Explicit business injection: local UART or LoRa gateway downlink. No autostart."""
import hashlib
import json
import re
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

MAC = re.compile(r'^(?:[0-9a-f]{2}:){5}[0-9a-f]{2}$')
REQUEST = re.compile(r'^[A-Za-z0-9_-]{8,64}$')
LOOPBACK = ('127.0.0.1', 'localhost', '[::1]')


class InjectError(RuntimeError):
    code = 'INJECT_DEVICE_ERROR'


class InjectNotConfigured(InjectError):
    code = 'INJECT_NOT_CONFIGURED'


class InjectInvalid(InjectError):
    code = 'INJECT_INVALID'


def _edge(port, node_id):
    from tools.mid_edge.client import Edge
    return Edge(port, node_id, baudrate=460800)


def _http_json(url, body, timeout=8):
    request = urllib.request.Request(url, data=json.dumps(body).encode('utf-8'), method='POST',
                                     headers={'Content-Type': 'application/json'})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=timeout) as response:
        return json.loads(response.read())


class SerialInjector:
    """Configured UART ports or a loopback LoRa gateway. Nothing opens until send()."""

    def __init__(self, config_path=None, edge_factory=None, max_payload_bytes=124, requester=None):
        self.config_path = Path(config_path) if config_path else Path('data/inject.json')
        self.edge_factory = edge_factory or _edge
        self.requester = requester or _http_json
        self.max_payload_bytes = int(max_payload_bytes)
        self.lock = threading.Lock()
        self.last = None
        self.last_error = None

    def config(self):
        empty = dict(schema='network.inject.v1', transport='uart', ports={}, lora_base='http://127.0.0.1:8780',
                     max_payload_bytes=self.max_payload_bytes)
        if not self.config_path.exists():
            return empty
        raw = json.loads(self.config_path.read_text(encoding='utf-8'))
        if not isinstance(raw, dict) or raw.get('schema') not in ('network.inject.v1', 'network.inject.v2'):
            raise InjectInvalid('inject config must be network.inject.v1/v2')
        transport = raw.get('transport', 'uart')
        if transport not in ('uart', 'lora'):
            raise InjectInvalid('transport must be uart or lora')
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
        return dict(schema='network.inject.v2', transport=transport, ports=clean,
                    lora_base=lora_base, max_payload_bytes=limit)

    def status(self):
        try:
            value = self.config()
            configured = bool(value['ports']) if value['transport'] == 'uart' else bool(value['lora_base'])
            return dict(schema='network.inject.v2', configured=configured,
                        ports=sorted(value['ports']) if value['transport'] == 'uart' else [],
                        max_payload_bytes=value['max_payload_bytes'], transport=value['transport'],
                        lora_base=value['lora_base'] if value['transport'] == 'lora' else None,
                        firmware_change_required=value['transport'] == 'lora',
                        last=self.last, last_error=self.last_error)
        except (OSError, ValueError, InjectInvalid) as exc:
            return dict(schema='network.inject.v2', configured=False, ports=[],
                        max_payload_bytes=self.max_payload_bytes, transport='uart',
                        lora_base=None, firmware_change_required=False,
                        last=self.last, last_error=str(exc))

    def send(self, origin, dst, payload_hex, request_id):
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
        with self.lock:
            value = self.config()
            if len(raw) > value['max_payload_bytes']:
                raise InjectInvalid('payload exceeds ' + str(value['max_payload_bytes']) + ' bytes')
            if value['transport'] == 'lora':
                return self._send_lora(value, origin, dst, payload_hex, raw, digest, request_id)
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
        result = dict(accepted=True, delivery_status='lora_' + state, origin=origin, dst=dst,
                      seq=int(command.get('packet_seq') or 0), origin_boot=int(command.get('target_boot') or 0),
                      command_id=command.get('cmd_id'), state=state, payload_sha256=digest)
        self.last = dict(request_id=request_id, origin=origin, dst=dst, payload_bytes=len(raw),
                         sent_at=int(time.time() * 1000), result=result)
        self.last_error = None
        return dict(result, request_id=request_id, transport='lora', records=[])
