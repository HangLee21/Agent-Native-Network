"""Validated, serialized operations for embedding in the sole UART reader.

The caller supplies exchange(command), which must return the matching nonce reply,
preserve other serial events, and run only on the reader's owning thread.
"""
import hashlib
import json
import re
import sqlite3
import threading
import time

MAC = re.compile(r'^[0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5}$')
REQUEST_ID = re.compile(r'^[A-Za-z0-9_-]{8,96}$')
TTL_MAX_MS = 120000


def fail(error):
    return {'ok': False, 'reply': None, 'error': error}


class Controller:
    def __init__(self, db_path, exchange):
        self.db = sqlite3.connect(db_path, check_same_thread=False)
        self.db.execute('CREATE TABLE IF NOT EXISTS requests (id TEXT PRIMARY KEY, digest TEXT NOT NULL, result TEXT)')
        self.db.execute('CREATE TABLE IF NOT EXISTS filter_lease (slot INTEGER PRIMARY KEY CHECK(slot=1), mac TEXT NOT NULL, lease_id TEXT NOT NULL)')
        self.db.execute('CREATE TABLE IF NOT EXISTS route_probe_budget (mac TEXT NOT NULL, lease_id TEXT NOT NULL, count INTEGER NOT NULL, PRIMARY KEY(mac,lease_id))')
        self.db.commit()
        self.exchange = exchange
        self.lock = threading.Lock()
        # A persisted lease found on startup is always recovered before reuse.
        self.deadline = None
        self.restore_info = None

    def _lease(self):
        return self.db.execute('SELECT mac,lease_id FROM filter_lease WHERE slot=1').fetchone()

    def _info(self, mac):
        value = self.exchange({'cmd': 'info'})
        if not isinstance(value, dict) or value.get('cmd') != 'info' or value.get('ok') is not True or str(value.get('node_id', '')).lower() != mac or type(value.get('link_filter_enabled')) is not bool:
            return None
        return value

    def _restore(self):
        self.restore_info = None
        lease = self._lease()
        if lease is None:
            self.deadline = None
            return True
        mac, _ = lease
        self.deadline = None  # unknown or expired remains recovery_pending
        try:
            info = self._info(mac)
            if info is None:
                return False
            if info['link_filter_enabled']:
                reply = self.exchange({'cmd': 'link_filter', 'clear': True})
                if not isinstance(reply, dict) or reply.get('cmd') != 'link_filter' or reply.get('ok') is not True or str(reply.get('node_id', '')).lower() != mac:
                    return False
            check = self._info(mac)
            if check is None or check['link_filter_enabled'] is not False:
                return False
            self.db.execute('DELETE FROM filter_lease WHERE slot=1')
            self.db.commit()
            self.restore_info = check
            return True
        except Exception:
            return False

    def recover_due(self):
        """Called regularly by the serial-owning loop, including with no client."""
        with self.lock:
            if self._lease() and (self.deadline is None or time.monotonic() >= self.deadline):
                return self._restore()
            return True

    def _filter(self, mac, args, info):
        lease_id = args.get('lease_id')
        if not isinstance(lease_id, str) or not REQUEST_ID.fullmatch(lease_id):
            return fail('invalid_filter_lease')
        clear = set(args) == {'clear', 'lease_id'} and args.get('clear') is True
        allow = args.get('allow')
        valid_allow = (set(args) == {'allow', 'lease_id', 'ttl_ms'} and isinstance(allow, list) and len(allow) <= 8 and all(isinstance(item, str) and MAC.fullmatch(item) for item in allow) and type(args.get('ttl_ms')) is int and 1000 <= args['ttl_ms'] <= TTL_MAX_MS)
        if not clear and not valid_allow:
            return fail('invalid_filter_lease')
        lease = self._lease()
        if lease and (lease[0] != mac or lease[1] != lease_id):
            return fail('filter_lease_owned_by_other')
        if lease and (self.deadline is None or time.monotonic() >= self.deadline):
            return fail('filter_recovery_pending')
        if clear:
            if not lease:
                return fail('filter_lease_not_found')
            return {'ok': True, 'reply': {'restored': True, 'readback': self.restore_info}, 'error': None} if self._restore() else fail('filter_recovery_pending')
        if not lease:
            if info['link_filter_enabled']:
                return fail('filter_original_unknown')
            self.db.execute('INSERT INTO filter_lease(slot,mac,lease_id) VALUES(1,?,?)', (mac, lease_id))
            self.db.commit()  # durable before any filter write
        elif not info['link_filter_enabled']:
            self._restore()
            return fail('filter_state_changed')
        try:
            reply = self.exchange({'cmd': 'link_filter', 'allow': allow})
            confirmed = (isinstance(reply, dict) and reply.get('cmd') == 'link_filter' and reply.get('ok') is True and str(reply.get('node_id', '')).lower() == mac and reply.get('link_filter_enabled') is True)
            check = self._info(mac) if confirmed else None
            if check is None or check['link_filter_enabled'] is not True:
                self._restore()
                return fail('filter_result_unknown')
            self.deadline = time.monotonic() + args['ttl_ms'] / 1000.0
            return {'ok': True, 'reply': reply, 'error': None}
        except Exception:
            self._restore()
            return fail('filter_result_unknown')

    def handle(self, request):
        if not isinstance(request, dict) or set(request) != {'request_id', 'expected_mac', 'cmd', 'args'}:
            return fail('invalid_request')
        rid, mac, cmd, args = (request[k] for k in ('request_id', 'expected_mac', 'cmd', 'args'))
        if not isinstance(rid, str) or not REQUEST_ID.fullmatch(rid) or not isinstance(mac, str) or not MAC.fullmatch(mac) or not isinstance(args, dict):
            return fail('invalid_request')
        if cmd in ('info', 'field_status', 'neighbors') and not args:
            pass
        elif cmd == 'field_records' and set(args) <= {'after', 'limit'} and all(type(args[k]) is int for k in args) and 0 <= args.get('after', 0) <= 9007199254740991 and 1 <= args.get('limit', 8) <= 8:
            pass
        elif cmd in ('send', 'send_manual') and set(args) == {'dst', 'payload_hex'} and isinstance(args['dst'], str) and MAC.fullmatch(args['dst']) and isinstance(args['payload_hex'], str) and len(args['payload_hex']) <= 320 and len(args['payload_hex']) % 2 == 0 and re.fullmatch(r'[0-9a-fA-F]*', args['payload_hex']):
            pass
        elif cmd == 'route_probe' and set(args) == {'dst','expected_boot','lease_id'} and isinstance(args['dst'],str) and MAC.fullmatch(args['dst']) and type(args['expected_boot']) is int and 0 < args['expected_boot'] <= 0xffffffff and isinstance(args['lease_id'],str) and REQUEST_ID.fullmatch(args['lease_id']):
            pass
        elif cmd == 'link_filter':
            pass
        else:
            return fail('invalid_or_unsupported_command')
        canonical = json.dumps({'expected_mac': mac.lower(), 'cmd': cmd, 'args': args}, sort_keys=True, separators=(',', ':'))
        digest = hashlib.sha256(canonical.encode()).hexdigest()
        with self.lock:
            if cmd != 'send_manual' and self._lease() and (self.deadline is None or time.monotonic() >= self.deadline):
                self._restore()
            if cmd in ('send', 'send_manual', 'link_filter', 'route_probe'):
                row = self.db.execute('SELECT digest,result FROM requests WHERE id=?', (rid,)).fetchone()
                if row:
                    if row[0] != digest:
                        return fail('request_id_conflict')
                    return json.loads(row[1]) if row[1] else fail('previous_result_unknown')
                self.db.execute('INSERT INTO requests(id,digest) VALUES (?,?)', (rid, digest))
                self.db.commit()  # reserve before any side effect, including process death
            try:
                info = self._info(mac.lower())
                if info is None:
                    result = fail('board_identity_unverified')
                elif cmd == 'send_manual' and self._lease():
                    result = fail('manual_lease_active_or_recovery_pending')
                elif cmd == 'send_manual' and info['link_filter_enabled']:
                    result = fail('manual_filter_enabled')
                elif cmd == 'route_probe':
                    lease = self._lease()
                    if not lease or lease != (mac.lower(),args['lease_id']) or self.deadline is None or time.monotonic() >= self.deadline:
                        result = fail('route_probe_lease_unavailable')
                    elif info['link_filter_enabled'] is not True or type(info.get('boot_id')) is not int or info['boot_id'] != args['expected_boot']:
                        result = fail('route_probe_identity_or_filter_changed')
                    else:
                        row = self.db.execute('SELECT count FROM route_probe_budget WHERE mac=? AND lease_id=?', lease).fetchone()
                        if row and row[0] >= 1:
                            result = fail('route_probe_budget_exhausted')
                        else:
                            self.db.execute('INSERT INTO route_probe_budget(mac,lease_id,count) VALUES(?,?,1) ON CONFLICT(mac,lease_id) DO UPDATE SET count=count+1', lease)
                            self.db.commit()  # Reserve budget before possible RREQ; never retry unknown.
                            reply = self.exchange({'cmd':'route_probe','dst':args['dst'],'expected_boot':args['expected_boot']})
                            if not isinstance(reply,dict) or reply.get('cmd') != 'route_probe' or str(reply.get('node_id','')).lower()!=mac.lower() or reply.get('boot_id') != args['expected_boot'] or type(reply.get('ok')) is not bool:
                                result = fail('board_reply_unverified')
                            elif not reply['ok']:
                                result = fail('route_probe_unsupported' if reply.get('error')=='unknown_command' else str(reply.get('error','board_rejected')))
                            elif type(reply.get('route_request')) is not int or not 0 < reply['route_request'] <= 0xffffffff:
                                result = fail('board_reply_unverified')
                            else:
                                result = {'ok':True,'reply':reply,'error':None}
                elif cmd == 'link_filter':
                    result = self._filter(mac.lower(), args, info)
                else:
                    board_cmd = 'send' if cmd == 'send_manual' else cmd
                    reply = info if cmd == 'info' else self.exchange({'cmd': board_cmd, **args})
                    if not isinstance(reply, dict) or reply.get('cmd') != board_cmd or str(reply.get('node_id', '')).lower() != mac.lower() or type(reply.get('ok')) is not bool:
                        result = fail('board_reply_unverified')
                    else:
                        if cmd == 'info':
                            reply = dict(reply)
                            lease = self._lease()
                            reply['tailnet_control'] = {'filter_lease_supported': True, 'lease_state': ('none' if lease is None else 'active' if self.deadline is not None else 'recovery_pending'), 'lease_id': lease[1] if lease else None, 'ttl_max_ms': TTL_MAX_MS}
                        result = {'ok': reply['ok'], 'reply': reply, 'error': None if reply['ok'] else str(reply.get('error', 'board_rejected'))}
            except Exception:
                result = fail('board_result_unknown')
            if cmd in ('send', 'send_manual', 'link_filter', 'route_probe'):
                self.db.execute('UPDATE requests SET result=? WHERE id=?', (json.dumps(result), rid))
                self.db.commit()
            return result
