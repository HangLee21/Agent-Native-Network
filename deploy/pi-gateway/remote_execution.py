"""Durable at-most-once command execution adapters; no cloud transport."""
import hashlib
import http.client
import json
import collections
import re
import sqlite3
import time
import uuid

from tailnet_client import TailnetClient, TailnetError, TailnetTransientError
from packet_event_evidence import match_rx_local
from topology_server import validate_tx_config

MAC = re.compile(r'^(?:[0-9a-f]{2}:){5}[0-9a-f]{2}$')
IDENT = re.compile(r'^[A-Za-z0-9_-]{1,96}$')


def local_json(port, method, path, body=None):
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=8)
    data = json.dumps(body, separators=(',', ':')).encode() if body is not None else None
    try:
        conn.request(method, path, body=data, headers={'Content-Type': 'application/json'})
        response = conn.getresponse()
        raw = response.read(262145)
        if response.status != 200 or len(raw) > 262144:
            raise RuntimeError('local receiver refused or outcome unknown')
        obj = json.loads(raw.decode('utf-8'))
        if not isinstance(obj, dict):
            raise RuntimeError('invalid local response')
        return obj
    finally:
        conn.close()


def validate(command, site, gateway):
    required = {'request_id', 'site_id', 'gateway_id', 'transport', 'src', 'dst', 'payload_hex'}
    if not isinstance(command, dict) or set(command) != required:
        raise ValueError('invalid fields')
    if not isinstance(command['request_id'], str) or not IDENT.fullmatch(command['request_id']):
        raise ValueError('invalid request identity')
    if command['site_id'] != site or command['gateway_id'] != gateway:
        raise ValueError('site or gateway mismatch')
    if command['transport'] not in ('lora', 'tailscale'):
        raise ValueError('unsupported transport')
    for key in ('src', 'dst'):
        if (not isinstance(command[key], str) or not MAC.fullmatch(command[key]) or
                command[key] == '00:00:00:00:00:00' or int(command[key][:2], 16) & 1):
            raise ValueError('node identity must be canonical MAC')
    if command['src'] == command['dst']:
        raise ValueError('source and destination must differ')
    data = command['payload_hex']
    maximum = 124 if command['transport'] == 'lora' else 160
    if not isinstance(data, str) or not re.fullmatch(r'(?:[0-9a-f]{2}){1,%d}' % maximum, data):
        raise ValueError('invalid payload')
    return command


def node_inventory(snapshot, modes, health, elapsed_ms=0, verified=None):
    """Derive real observed MACs and independently verified fresh capabilities."""
    if not isinstance(snapshot, dict) or snapshot.get('schema') != 'lora.topology.v1':
        raise ValueError('invalid topology snapshot')
    receiver = snapshot.get('receiver')
    rows = snapshot.get('reports')
    if not isinstance(receiver, dict) or not isinstance(rows, list) or len(rows) > 128:
        raise ValueError('invalid topology snapshot')
    route = (receiver.get('worker_state') == 'running' and receiver.get('gateway_observed') is True and
             receiver.get('route_ready') is True)
    result = []
    seen = set()
    counts = collections.Counter(row['report']['node_number'] for row in rows
                                 if isinstance(row, dict) and isinstance(row.get('report'), dict) and
                                 type(row['report'].get('node_number')) is int)
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get('report'), dict): continue
        report = row['report'];mac = report.get('observer_id');age = row.get('pc_receive_age_ms')
        if (not isinstance(mac, str) or not MAC.fullmatch(mac) or mac in seen or
                mac == '00:00:00:00:00:00' or int(mac[:2], 16) & 1): continue
        seen.add(mac)
        number = report.get('node_number')
        if type(number) is not int or not 1 <= number <= 255 or counts[number] != 1: continue
        boot, seq = report.get('observer_boot'), report.get('report_seq')
        if any(type(x) is not int or not 1 <= x <= 0xffffffff for x in (boot, seq)): continue
        age = age + elapsed_ms if type(age) is int and age >= 0 else None
        if age is not None and age > 9007199254740991: age = None
        evidence = health.get(mac)
        confirmed = bool(verified and verified.get(mac) is True)
        tailscale = bool(confirmed and 'tailscale' in modes and receiver.get('worker_state') == 'running' and
                         receiver.get('gateway_observed') is True and age is not None and age < 30000 and evidence and
                         evidence.get('boot_id') == report.get('observer_boot') and
                         0 <= evidence.get('health_age_ms', 30000) < 30000 and evidence.get('ready') is True)
        result.append({'mac': mac, 'node_number': number, 'observed_age_ms': age,
                       'observer_boot': boot, 'report_seq': seq,
                       'lora': bool(confirmed and 'lora' in modes and route and age is not None and age < 10000),
                       'tailscale': tailscale})
    return result


class ExecutionStore:
    """One row per ID; dispatch is committed before any possible device side effect."""
    def __init__(self, path):
        self.db = sqlite3.connect(str(path), timeout=5, isolation_level=None)
        self.db.execute('PRAGMA synchronous=FULL')
        self.db.execute('CREATE TABLE IF NOT EXISTS remote_execution (request_id TEXT PRIMARY KEY, digest TEXT NOT NULL, status TEXT NOT NULL, result TEXT NOT NULL)')
        if 'batch_owner' not in {r[1] for r in self.db.execute('PRAGMA table_info(remote_execution)')}:
            self.db.execute('ALTER TABLE remote_execution ADD COLUMN batch_owner TEXT')

    def close(self): self.db.close()

    def recover_inflight(self):
        # Caller must exclusively own this state directory before startup recovery.
        result = json.dumps({'status': 'unknown', 'reason': 'process_interrupted_after_reservation'})
        self.db.execute("UPDATE remote_execution SET status='unknown', result=? WHERE status='dispatching'", (result,))

    def reserve_batch(self, commands, owner):
        rows=[]
        for command in commands:
            raw=json.dumps(command,sort_keys=True,separators=(',',':'),ensure_ascii=True)
            rows.append((command['request_id'],hashlib.sha256(raw.encode()).hexdigest()))
        if len({r[0] for r in rows})!=len(rows):raise ValueError('duplicate request identity')
        self.db.execute('BEGIN IMMEDIATE')
        try:
            for rid,digest in rows:
                if self.db.execute('SELECT 1 FROM remote_execution WHERE request_id=?',(rid,)).fetchone():raise ValueError('request identity already used')
                self.db.execute('INSERT INTO remote_execution(request_id,digest,status,result,batch_owner) VALUES (?,?,?,?,?)',
                                (rid,digest,'dispatching',json.dumps({'status':'dispatching'}),owner))
            self.db.execute('COMMIT')
        except BaseException:
            if self.db.in_transaction:self.db.execute('ROLLBACK')
            raise

    def complete_reserved(self, request_id, result):
        if not isinstance(result,dict) or result.get('status') not in ('source_accepted','rejected','unknown'):raise ValueError('invalid reserved result')
        cur=self.db.execute("UPDATE remote_execution SET status=?,result=? WHERE request_id=? AND status='dispatching'",(result['status'],json.dumps(result,separators=(',',':')),request_id))
        if cur.rowcount!=1:raise ValueError('reserved request state changed')

    def retire_batch(self, commands, owner):
        self.db.execute('BEGIN IMMEDIATE')
        try:
            for command in commands:
                raw=json.dumps(command,sort_keys=True,separators=(',',':'),ensure_ascii=True)
                digest=hashlib.sha256(raw.encode()).hexdigest();rid=command['request_id']
                row=self.db.execute('SELECT digest,batch_owner FROM remote_execution WHERE request_id=?',(rid,)).fetchone()
                if row and (row[0]!=digest or row[1]!=owner):raise ValueError('resolution packet identity conflict')
                if not row:self.db.execute('INSERT INTO remote_execution(request_id,digest,status,result,batch_owner) VALUES (?,?,?,?,?)',
                    (rid,digest,'unknown',json.dumps({'status':'unknown','reason':'resolved_without_dispatch_evidence'}),owner))
            self.db.execute('COMMIT')
        except BaseException:
            if self.db.in_transaction:self.db.execute('ROLLBACK')
            raise

    def execute(self, command, adapter):
        raw = json.dumps(command, sort_keys=True, separators=(',', ':'), ensure_ascii=True)
        digest = hashlib.sha256(raw.encode()).hexdigest()
        rid = command['request_id']
        self.db.execute('BEGIN IMMEDIATE')
        try:
            previous = self.db.execute('SELECT digest,result,batch_owner FROM remote_execution WHERE request_id=?', (rid,)).fetchone()
            if previous:
                self.db.execute('COMMIT')
                if previous[2] is not None:raise ValueError('request identity belongs to batch')
                if previous[0] != digest:
                    raise ValueError('request identity reused with different content')
                return json.loads(previous[1])
            pending = {'status': 'dispatching'}
            self.db.execute('INSERT INTO remote_execution(request_id,digest,status,result) VALUES (?,?,?,?)', (rid, digest, 'dispatching', json.dumps(pending)))
            self.db.execute('COMMIT')
        except BaseException:
            if self.db.in_transaction: self.db.execute('ROLLBACK')
            raise
        try:
            result = adapter(command)
            if not isinstance(result, dict) or result.get('status') not in ('submitted', 'source_accepted', 'rejected', 'unknown'):
                raise ValueError('invalid adapter result')
        except Exception:
            result = {'status': 'unknown', 'reason': 'execution_outcome_unknown'}
        self.db.execute('UPDATE remote_execution SET status=?,result=? WHERE request_id=? AND status=?',
                        (result['status'], json.dumps(result, separators=(',', ':')), rid, 'dispatching'))
        return result


class Adapters:
    def __init__(self, config, *, request=local_json, tailnet_factory=TailnetClient):
        self.config = config
        self.request = request
        self.tailnet_factory = tailnet_factory

    def __call__(self, command):
        return self.execute(command)

    def execute(self, command, pre_dispatch=None):
        if command['transport'] == 'tailscale': return self.tailscale(command, pre_dispatch)
        return self.lora(command, pre_dispatch)

    def available(self, enabled):
        modes = []
        if 'tailscale' in enabled:
            try:
                cfg = self.config['tailscale']
                if cfg.get('manual_contract_verified') is True and self.tailnet_factory(cfg['mapping']).nodes:
                    modes.append('tailscale')
            except Exception:
                pass
        if 'lora' in enabled:
            try:
                cfg = self.config['lora'];port = cfg['http_port'];tx = cfg['tx_config']
                if (cfg.get('enabled') is not True or type(port) is not int or not 1024 <= port <= 65535 or
                        port != self.config.get('topology_http_port') or not {'freq','rfch'} <= set(tx)):
                    raise ValueError('LoRa configuration incomplete')
                validate_tx_config(tx)
                commands = self.request(port, 'GET', '/api/v1/lora/commands')
                snapshot = self.request(port, 'GET', '/api/v1/lora/topology')
                r = snapshot['receiver']
                if commands.get('schema') == 'lora.commands.v1' and r.get('worker_state') == 'running' and r.get('gateway_observed') is True and r.get('route_ready') is True:
                    modes.append('lora')
            except Exception:
                pass
        return modes

    def destination_receipt(self, command, result, diagnostics=None, deadline=None):
        diag = diagnostics if diagnostics is not None else {}
        diag.update(reason='unsupported', retryable=False)
        if command['transport'] != 'tailscale' or result.get('status') != 'source_accepted':
            return None
        cfg = self.config.get('tailscale')
        try:
            client = self.tailnet_factory(cfg['mapping'])
            def remaining():
                left=12 if deadline is None else min(12,deadline-time.monotonic())
                if left<=0:raise TimeoutError('observation budget exhausted')
                return left
            info = client.call(command['dst'], 'info', {}, uuid.uuid4().hex, timeout=remaining())
            boot = info.get('boot_id')
            if type(boot) is not int or not 1 <= boot <= 0xffffffff:
                diag.update(reason='observer_boot_invalid', retryable=False)
                return None
            args = {'boot_id': boot, 'origin': command['src'], 'origin_boot': result['origin_boot'],
                    'seq': result['packet_seq'], 'dst': command['dst'], 'payload_hex': command['payload_hex']}
            reply = client.call(command['dst'], 'cached_find', args, uuid.uuid4().hex, timeout=remaining())
            age = reply.get('age_ms')
            if (reply.get('source') != 'reader_cache' or reply.get('observer') != command['dst'] or
                    reply.get('boot_id') != boot or type(age) is not int or age < 0 or
                    not isinstance(reply.get('records'), list)):
                diag.update(reason='cache_identity_or_shape_invalid', retryable=False)
                return None
            if age > 30000 or reply.get('stale') is True:
                diag.update(reason='cache_stale', retryable=True)
                return None
            for row in reply['records']:
                if (isinstance(row, dict) and row.get('kind') == 'destination_received' and
                        all(row.get(k) == v for k, v in args.items() if k != 'boot_id') and
                        type(row.get('cursor')) is int and row['cursor'] > 0):
                    diag.update(reason='matched', retryable=False)
                    return {'origin': command['src'], 'origin_boot': result['origin_boot'],
                            'seq': result['packet_seq'], 'dst': command['dst'], 'payload_hex': command['payload_hex'],
                            'observer': command['dst'], 'observer_boot': boot,
                            'kind': 'destination_received', 'source': 'reader_cache'}
            diag.update(reason='cache_no_match_history_gap' if reply.get('gap') is True else 'cache_no_match', retryable=True)
        except TimeoutError:
            diag.update(reason='observation_budget_expired', retryable=False)
        except TailnetTransientError:
            diag.update(reason='cache_transport_transient', retryable=True)
        except TailnetError:
            diag.update(reason='cache_remote_or_identity_rejected', retryable=False)
        except Exception:
            diag.update(reason='cache_read_unavailable', retryable=False)
        return None

    def journal_observation(self, command, result, deadline=None):
        cfg=self.config.get('tailscale')
        if (command.get('transport')!='tailscale' or result.get('status')!='source_accepted' or
                not isinstance(cfg,dict) or cfg.get('rx_journal_enabled') is not True):
            return None, 'journal_not_enabled'
        try:
            client=self.tailnet_factory(cfg['mapping'])
            def remaining():
                left=12 if deadline is None else min(12,deadline-time.monotonic())
                if left<=0:raise TimeoutError('observation budget exhausted')
                return left
            info=client.call(command['dst'],'info',{},uuid.uuid4().hex,timeout=remaining())
            boot=info.get('boot_id')
            if type(boot) is not int or not 1<=boot<=0xffffffff:return None,'journal_boot_invalid'
            source={'origin':command['src'],'origin_boot':result['origin_boot'],'seq':result['packet_seq'],
                    'dst':command['dst'],'payload_hex':command['payload_hex']}
            reply=client.call(command['dst'],'rx_journal_find',dict(source,boot_id=boot,session=None),uuid.uuid4().hex,timeout=remaining())
            event=reply.get('evidence')
            if event is None:return None,'journal_no_match'
            if not isinstance(event,dict) or event.get('session')!=reply.get('session') or event.get('kind')!='rx_local' or event.get('source')!='packet_events_journal':
                return None,'journal_reply_invalid'
            raw={'type':'event','session':event.get('session'),'ordinal':event.get('ordinal'),
                 'received_unix_ms':event.get('received_unix_ms'),
                 'event':{'schema':'mid.serial.v1','event':'rx_local','node_id':event.get('observer'),
                          'boot_id':event.get('observer_boot'),**{k:event.get(k) for k in source}}}
            matched=match_rx_local(raw,source,command['dst'],boot)
            return (matched,'journal_rx_local') if matched is not None else (None,'journal_reply_invalid')
        except TimeoutError:return None,'observation_budget_expired'
        except TailnetTransientError:return None,'journal_transport_transient'
        except TailnetError:return None,'journal_unavailable_or_identity_rejected'
        except Exception:return None,'journal_read_unavailable'

    def lora_feedback(self, result):
        cfg = self.config.get('lora', {})
        try:
            snapshot = self.request(cfg['http_port'], 'GET', '/api/v1/lora/commands')
            for row in snapshot.get('commands', []):
                if isinstance(row, dict) and row.get('cmd_id') == result.get('gateway_command_id'):
                    status = row.get('gateway_tx_status')
                    error = row.get('gateway_tx_error')
                    if status in ('pending', 'accepted', 'rejected', 'unknown_timeout', 'unknown_socket_closed'):
                        safe_error = error if isinstance(error, str) and re.fullmatch(r'[A-Z0-9_]{1,64}', error) else None
                        return 'gateway_'+status+(':'+safe_error if safe_error else '')+'; destination_unconfirmed'
        except Exception:
            pass
        return 'gateway_feedback_unknown; destination_unconfirmed'

    def tailscale(self, command, pre_dispatch=None):
        cfg = self.config.get('tailscale')
        if not isinstance(cfg, dict) or not cfg.get('mapping'):
            return {'status': 'rejected', 'reason': 'tailscale_not_configured'}
        client = self.tailnet_factory(cfg['mapping'])
        if command['src'] not in client.nodes or command['dst'] not in client.nodes:
            return {'status': 'rejected', 'reason': 'node_mapping_missing'}
        # Fixed-length deterministic ID obeys the board-owner request contract.
        device_id = 'rc_' + hashlib.sha256((command['site_id']+'\0'+command['request_id']).encode()).hexdigest()[:48]
        if pre_dispatch is not None and not pre_dispatch():
            return {'status': 'rejected', 'reason': 'node_capability_or_identity_stale'}
        reply = client.call(command['src'], 'send_manual',
                            {'dst': command['dst'], 'payload_hex': command['payload_hex']}, device_id, timeout=12)
        if (reply.get('cmd') != 'send' or reply.get('ok') is not True or
                str(reply.get('node_id', '')).lower() != command['src'] or
                str(reply.get('origin', '')).lower() != command['src'] or
                str(reply.get('dst', '')).lower() != command['dst'] or
                any(type(reply.get(k)) is not int or not 1 <= reply[k] <= 0xffffffff for k in ('origin_boot', 'packet_seq'))):
            return {'status': 'unknown', 'reason': 'source_receipt_identity_unverified'}
        return {'status': 'source_accepted', 'origin_boot': reply['origin_boot'],
                'packet_seq': reply['packet_seq'], 'destination_status': 'unknown'}

    def lora(self, command, pre_dispatch=None):
        cfg = self.config.get('lora')
        if not isinstance(cfg, dict) or cfg.get('enabled') is not True:
            return {'status': 'rejected', 'reason': 'lora_not_configured'}
        port, tx = cfg.get('http_port'), cfg.get('tx_config')
        if (type(port) is not int or not 1024 <= port <= 65535 or port != self.config.get('topology_http_port') or
                not isinstance(tx, dict) or not {'freq', 'rfch'} <= set(tx)):
            return {'status': 'rejected', 'reason': 'explicit_lora_settings_required'}
        try:
            validate_tx_config(tx)
            # Receive-only handler returns 404 for this explicit capability endpoint.
            capabilities = self.request(port, 'GET', '/api/v1/lora/commands')
            snapshot = self.request(port, 'GET', '/api/v1/lora/topology')
        except Exception:
            return {'status': 'rejected', 'reason': 'downlink_receiver_unavailable'}
        receiver = snapshot.get('receiver')
        if (capabilities.get('schema') != 'lora.commands.v1' or not isinstance(receiver, dict) or
                receiver.get('worker_state') != 'running' or receiver.get('gateway_observed') is not True or
                receiver.get('route_ready') is not True):
            return {'status': 'rejected', 'reason': 'lora_route_not_ready'}
        rows = snapshot.get('reports', [])
        if not isinstance(rows, list) or not any(isinstance(r, dict) and isinstance(r.get('report'), dict) and
                r['report'].get('observer_id') == command['src'] and type(r.get('pc_receive_age_ms')) is int and
                0 <= r['pc_receive_age_ms'] < 10000 for r in rows):
            return {'status': 'rejected', 'reason': 'source_report_unavailable_or_stale'}
        body = {'operation': 'send', 'target': command['src'], 'dst': command['dst'],
                'payload_hex': command['payload_hex'], 'ttl_ms': 10000, 'tx_config': tx}
        if pre_dispatch is not None and not pre_dispatch():
            return {'status': 'rejected', 'reason': 'node_capability_or_identity_stale'}
        reply = self.request(port, 'POST', '/api/v1/lora/command', body)
        entry = reply.get('command')
        if (reply.get('ok') is not True or not isinstance(entry, dict) or entry.get('target') != command['src'] or
                entry.get('dst') != command['dst'] or entry.get('payload_hex') != command['payload_hex'] or
                not isinstance(entry.get('cmd_id'), str)):
            return {'status': 'unknown', 'reason': 'gateway_receipt_identity_unverified'}
        return {'status': 'submitted', 'gateway_command_id': entry['cmd_id'],
                'gateway_tx_status': entry.get('gateway_tx_status', 'unknown'), 'destination_status': 'unknown'}
