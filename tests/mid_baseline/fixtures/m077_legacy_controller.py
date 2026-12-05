"""Validated, serialized operations for embedding in the sole UART reader.

The caller supplies exchange(command), which must return the matching nonce reply,
preserve other serial events, and run only on the reader's owning thread.
"""
import hashlib
import json
import math
import re
import secrets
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
        self.db.execute('CREATE TABLE IF NOT EXISTS safe_lease_runs (lease_id TEXT PRIMARY KEY, mac TEXT NOT NULL, status TEXT NOT NULL)')
        self.db.execute('CREATE TABLE IF NOT EXISTS safe_legacy_gate (slot INTEGER PRIMARY KEY CHECK(slot=1), enabled INTEGER NOT NULL CHECK(enabled IN (0,1)), generation INTEGER NOT NULL CHECK(generation>=0))')
        self.db.commit()
        self.exchange = exchange
        self.lock = threading.Lock()
        # A persisted lease found on startup is always recovered before reuse.
        self.deadline = None
        self.restore_info = None
        self.safe_phase = None
        self.safe_lease_deadline = None
        self.safe_last_clock = None

    def _boottime(self):
        if not hasattr(time, 'CLOCK_BOOTTIME'):
            raise RuntimeError('boottime_unavailable')
        now = time.clock_gettime(time.CLOCK_BOOTTIME)
        if not math.isfinite(now) or now < 0:
            self.safe_phase = None
            self.safe_lease_deadline = None
            raise RuntimeError('clock_invalid')
        if self.safe_last_clock is not None and now < self.safe_last_clock:
            self.safe_phase = None
            self.safe_lease_deadline = None
            raise RuntimeError('clock_regressed')
        self.safe_last_clock = now
        return now

    def _safe_block(self):
        return self.db.execute("SELECT 1 FROM safe_lease_runs WHERE status IN ('active','recovering') LIMIT 1").fetchone() is not None

    def _legacy_gate(self):
        row=self.db.execute('SELECT enabled FROM safe_legacy_gate WHERE slot=1').fetchone()
        return bool(row and row[0])

    def _enable_legacy_gate(self):
        self.db.execute('INSERT INTO safe_legacy_gate(slot,enabled,generation) VALUES(1,1,1) ON CONFLICT(slot) DO UPDATE SET enabled=1,generation=generation+1')

    def _gate_generation(self):
        row=self.db.execute('SELECT generation FROM safe_legacy_gate WHERE slot=1').fetchone()
        return row[0] if row else 0

    def _lease(self):
        return self.db.execute('SELECT mac,lease_id FROM filter_lease WHERE slot=1').fetchone()

    def _info(self, mac):
        value = self.exchange({'cmd': 'info'})
        if not isinstance(value, dict) or value.get('cmd') != 'info' or value.get('ok') is not True or str(value.get('node_id', '')).lower() != mac or type(value.get('link_filter_enabled')) is not bool:
            return None
        return value

    def _restore(self):
        self.restore_info = None
        self.safe_phase = None
        self.safe_lease_deadline = None
        self.db.execute("UPDATE safe_lease_runs SET status='recovering' WHERE status='active'")
        self.db.commit()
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
            self.db.execute("UPDATE safe_lease_runs SET status='closed' WHERE status='recovering'")
            self.db.commit()
            self.restore_info = check
            return True
        except Exception:
            return False

    def recover_due(self):
        """Called regularly by the serial-owning loop, including with no client."""
        with self.lock:
            if self._safe_block():
                if not self._lease():
                    self.db.execute("UPDATE safe_lease_runs SET status='closed' WHERE status IN ('active','recovering')")
                    self.db.commit()
                else:
                    try:
                        if self.safe_lease_deadline is None or self._boottime() >= self.safe_lease_deadline:
                            return self._restore()
                    except Exception:
                        return self._restore()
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

    def _safe_handle(self, request):
        if set(request) != {'request_id','expected_mac','cmd','args'}:
            return fail('invalid_request')
        rid, mac, cmd, args = (request[k] for k in ('request_id','expected_mac','cmd','args'))
        if not isinstance(rid,str) or not REQUEST_ID.fullmatch(rid) or not isinstance(mac,str) or not MAC.fullmatch(mac) or not isinstance(args,dict):
            return fail('invalid_request')
        mac=mac.lower()
        lease=args.get('lease_id')
        if not isinstance(lease,str) or not REQUEST_ID.fullmatch(lease):
            return fail('invalid_filter_lease')
        expected={'safe_open':{'lease_id','expected_boot','allow','ttl_ms'},
                  'phase_prepare':{'lease_id','expected_boot','expected_generation','ttl_ms'},
                  'phase_apply':{'lease_id','expected_boot','generation','token','allow'},
                  'phase_revoke':{'lease_id','expected_boot','generation','token'},
                  'send_leased':{'lease_id','expected_boot','generation','token','dst','payload_hex'},
                  'safe_close':{'lease_id'}}[cmd]
        if set(args)!=expected:
            return fail('invalid_request')
        if cmd!='safe_close' and (type(args['expected_boot']) is not int or not 0 < args['expected_boot'] <= 0xffffffff):
            return fail('invalid_request')
        if cmd in ('safe_open','phase_apply') and (not isinstance(args['allow'],list) or len(args['allow'])>8 or any(not isinstance(x,str) or not MAC.fullmatch(x) for x in args['allow'])):
            return fail('invalid_request')
        if cmd in ('safe_open','phase_prepare') and (type(args['ttl_ms']) is not int or not 1000<=args['ttl_ms']<=TTL_MAX_MS):
            return fail('invalid_request')
        gen=args.get('expected_generation') if cmd=='phase_prepare' else args.get('generation')
        if cmd in ('phase_prepare','phase_apply','phase_revoke','send_leased') and (type(gen) is not int or not 0<=gen<0xffffffff):
            return fail('invalid_request')
        if cmd in ('phase_apply','phase_revoke','send_leased') and (not isinstance(args['token'],str) or not re.fullmatch(r'[0-9a-f]{32}',args['token'])):
            return fail('invalid_request')
        if cmd=='send_leased' and (not isinstance(args['dst'],str) or not MAC.fullmatch(args['dst']) or not isinstance(args['payload_hex'],str) or not re.fullmatch(r'(?:[0-9a-fA-F]{2}){1,160}',args['payload_hex'])):
            return fail('invalid_request')
        digest=hashlib.sha256(json.dumps({'expected_mac':mac,'cmd':cmd,'args':args},sort_keys=True,separators=(',',':')).encode()).hexdigest()
        with self.lock:
            row=self.db.execute('SELECT digest,result FROM requests WHERE id=?',(rid,)).fetchone()
            if row:
                if row[0]!=digest: return fail('request_id_conflict')
                if not row[1]: return fail('previous_result_unknown')
                previous=json.loads(row[1])
                if cmd in ('safe_open','phase_prepare') and previous.get('ok') is True:
                    p=self.safe_phase; issued=previous.get('reply') or {}
                    try:
                        if not p or p['state']=='revoked' or p['token']!=issued.get('token') or self._boottime()>=p['deadline']:
                            return fail('previous_permit_expired_or_revoked')
                    except Exception:
                        return fail('previous_permit_expired_or_revoked')
                return previous
            self.db.execute('INSERT INTO requests(id,digest) VALUES(?,?)',(rid,digest));self.db.commit()
            try:
                result=self._safe_execute(mac,cmd,args)
            except Exception:
                result=fail('board_result_unknown')
            self.db.execute('UPDATE requests SET result=? WHERE id=?',(json.dumps(result),rid));self.db.commit()
            return result

    def _safe_execute(self, mac, cmd, args):
        lease=args['lease_id']
        row=self.db.execute('SELECT mac,status FROM safe_lease_runs WHERE lease_id=?',(lease,)).fetchone()
        if cmd=='safe_close':
            if row and row[0]!=mac: return fail('filter_lease_owned_by_other')
            if not row:
                self._enable_legacy_gate()
                self.db.execute("INSERT INTO safe_lease_runs VALUES(?,?,'closed')",(lease,mac));self.db.commit()
                return {'ok':True,'reply':{'closed':True,'never_opened':True},'error':None}
            if row[1]=='closed': return {'ok':True,'reply':{'closed':True},'error':None}
            if self._lease()!=(mac,lease): return fail('filter_recovery_pending')
            return {'ok':True,'reply':{'closed':True,'readback':self.restore_info},'error':None} if self._restore() else fail('filter_recovery_pending')
        try: now=self._boottime()
        except Exception: return fail('safe_clock_unavailable')
        if cmd=='safe_open':
            if row or self._safe_block() or self._lease(): return fail('safe_lease_unavailable')
            info=self._info(mac)
            if info is None or type(info.get('boot_id')) is not int or info['boot_id']!=args['expected_boot'] or info.get('link_filter_enabled') is not False:
                return fail('safe_identity_or_filter_changed')
            self._enable_legacy_gate()
            self.db.execute("INSERT INTO safe_lease_runs VALUES(?,?,'active')",(lease,mac));self.db.commit()
            self.safe_lease_deadline=now+args['ttl_ms']/1000
            if self._boottime()>=self.safe_lease_deadline:
                self.db.execute("UPDATE safe_lease_runs SET status='closed' WHERE lease_id=?",(lease,));self.db.commit()
                self.safe_lease_deadline=None
                return fail('safe_open_expired_before_filter')
            result=self._filter(mac,{'lease_id':lease,'allow':args['allow'],'ttl_ms':args['ttl_ms']},info)
            check=self._info(mac) if result['ok'] else None
            if not result['ok'] or check is None or type(check.get('boot_id')) is not int or check['boot_id']!=args['expected_boot'] or check.get('link_filter_enabled') is not True or self._boottime()>=self.safe_lease_deadline:
                if self._lease(): self._restore()
                else:
                    self.db.execute("UPDATE safe_lease_runs SET status='closed' WHERE lease_id=?",(lease,));self.db.commit()
                return fail('safe_open_unconfirmed_or_expired')
            self.safe_phase={'generation':0,'token':secrets.token_hex(16),'deadline':self.safe_lease_deadline,'state':'active','boot':args['expected_boot']}
            return {'ok':True,'reply':{'generation':0,'token':self.safe_phase['token'],'expires_boottime':self.safe_phase['deadline']},'error':None}
        if not row or row!=(mac,'active') or self._lease()!=(mac,lease) or self.safe_lease_deadline is None or now>=self.safe_lease_deadline:
            self.safe_phase=None
            return fail('safe_lease_unavailable')
        phase=self.safe_phase
        if not phase or phase['boot']!=args['expected_boot']:
            return fail('phase_unavailable')
        if cmd=='phase_prepare':
            if now>=phase['deadline'] or phase['generation']!=args['expected_generation'] or phase['state']!='active':
                return fail('phase_generation_conflict')
            generation=phase['generation']+1
            self.safe_phase={'generation':generation,'token':secrets.token_hex(16),'deadline':min(self.safe_lease_deadline,now+args['ttl_ms']/1000),'state':'prepared','boot':phase['boot']}
            p=self.safe_phase
            return {'ok':True,'reply':{'generation':generation,'token':p['token'],'expires_boottime':p['deadline']},'error':None}
        if phase['generation']!=args['generation'] or phase['token']!=args['token'] or now>=phase['deadline']:
            return fail('phase_unavailable')
        if cmd=='phase_revoke':
            phase['state']='revoked'
            return {'ok':True,'reply':{'generation':phase['generation'],'revoked':True},'error':None}
        if (cmd=='phase_apply' and phase['state']!='prepared') or (cmd=='send_leased' and phase['state']!='active'):
            return fail('phase_unavailable')
        info=self._info(mac)
        if info is None or type(info.get('boot_id')) is not int or info['boot_id']!=args['expected_boot'] or info.get('link_filter_enabled') is not True:
            self.safe_phase=None
            return fail('safe_identity_or_filter_changed')
        if self._boottime()>=min(phase['deadline'],self.safe_lease_deadline):
            self.safe_phase=None
            return fail('phase_expired_before_send')
        if cmd=='phase_apply':
            result=self._filter(mac,{'lease_id':lease,'allow':args['allow'],'ttl_ms':1000},info)
            check=self._info(mac) if result['ok'] else None
            if not result['ok'] or check is None or type(check.get('boot_id')) is not int or check['boot_id']!=args['expected_boot'] or check.get('link_filter_enabled') is not True or self._boottime()>=min(phase['deadline'],self.safe_lease_deadline):
                self.safe_phase=None
                return fail('phase_apply_unconfirmed_or_expired')
            phase['state']='active'
            # _filter also implements legacy renewal. Do not let its 1s deadline shorten this safe lease.
            self.deadline=time.monotonic()+max(0,self.safe_lease_deadline-self._boottime())
            return {'ok':True,'reply':{'generation':phase['generation'],'applied':True},'error':None}
        reply=self.exchange({'cmd':'send','dst':args['dst'],'payload_hex':args['payload_hex']})
        if not isinstance(reply,dict) or reply.get('cmd')!='send' or str(reply.get('node_id','')).lower()!=mac or type(reply.get('ok')) is not bool:
            return fail('board_reply_unverified')
        if reply['ok'] and (type(reply.get('origin_boot')) is not int or reply['origin_boot']!=args['expected_boot'] or str(reply.get('origin','')).lower()!=mac or str(reply.get('dst','')).lower()!=args['dst'].lower() or type(reply.get('packet_seq')) is not int or not 0<reply['packet_seq']<=0xffffffff):
            return fail('board_reply_unverified')
        return {'ok':reply['ok'],'reply':reply,'error':None if reply['ok'] else str(reply.get('error','board_rejected'))}

    def handle(self, request):
        if isinstance(request, dict) and request.get('cmd') == 'send_guarded':
            return self._guarded_send(request)
        if isinstance(request, dict) and request.get('cmd') in ('safe_open','phase_prepare','phase_apply','phase_revoke','send_leased','safe_close'):
            return self._safe_handle(request)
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
        elif cmd == 'link_filter':
            pass
        else:
            return fail('invalid_or_unsupported_command')
        canonical = json.dumps({'expected_mac': mac.lower(), 'cmd': cmd, 'args': args}, sort_keys=True, separators=(',', ':'))
        digest = hashlib.sha256(canonical.encode()).hexdigest()
        with self.lock:
            if cmd in ('send', 'send_manual', 'link_filter') and (self._legacy_gate() or self._safe_block()):
                return fail('legacy_control_fenced')
            if cmd != 'send_manual' and self._lease() and (self.deadline is None or time.monotonic() >= self.deadline):
                self._restore()
            if cmd in ('send', 'send_manual', 'link_filter'):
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
                            reply['tailnet_control'] = {'filter_lease_supported': True, 'lease_state': ('none' if lease is None else 'active' if self.deadline is not None else 'recovery_pending'), 'lease_id': lease[1] if lease else None, 'ttl_max_ms': TTL_MAX_MS, 'safe_phase_v1': hasattr(time, 'CLOCK_BOOTTIME'), 'guarded_send_v1': True, 'legacy_control_fenced': self._legacy_gate(), 'legacy_gate_generation':self._gate_generation()}
                        result = {'ok': reply['ok'], 'reply': reply, 'error': None if reply['ok'] else str(reply.get('error', 'board_rejected'))}
            except Exception:
                result = fail('board_result_unknown')
            if cmd in ('send', 'send_manual', 'link_filter'):
                self.db.execute('UPDATE requests SET result=? WHERE id=?', (json.dumps(result), rid))
                self.db.commit()
            return result

    def _guarded_send(self, request):
        if set(request)!={'request_id','expected_mac','cmd','args'}:
            return fail('invalid_request')
        rid,mac,args=request['request_id'],request['expected_mac'],request['args']
        if not isinstance(rid,str) or not REQUEST_ID.fullmatch(rid) or not isinstance(mac,str) or not MAC.fullmatch(mac) or not isinstance(args,dict) or set(args)!={'expected_boot','expected_gate_generation','dst','payload_hex'}:
            return fail('invalid_request')
        if type(args['expected_boot']) is not int or not 0<args['expected_boot']<=0xffffffff or type(args['expected_gate_generation']) is not int or not 0<=args['expected_gate_generation']<9007199254740991 or not isinstance(args['dst'],str) or not MAC.fullmatch(args['dst']) or not isinstance(args['payload_hex'],str) or not re.fullmatch(r'(?:[0-9a-fA-F]{2}){1,160}',args['payload_hex']):
            return fail('invalid_request')
        mac=mac.lower()
        digest=hashlib.sha256(json.dumps({'expected_mac':mac,'cmd':'send_guarded','args':args},sort_keys=True,separators=(',',':')).encode()).hexdigest()
        with self.lock:
            row=self.db.execute('SELECT digest,result FROM requests WHERE id=?',(rid,)).fetchone()
            if row:
                if row[0]!=digest: return fail('request_id_conflict')
                return json.loads(row[1]) if row[1] else fail('previous_result_unknown')
            self.db.execute('INSERT INTO requests(id,digest) VALUES(?,?)',(rid,digest));self.db.commit()
            try:
                if args['expected_gate_generation']!=self._gate_generation():
                    result=fail('manual_generation_changed')
                elif self._lease() or self._safe_block():
                    result=fail('manual_lease_active_or_recovery_pending')
                else:
                    info=self._info(mac)
                    if info is None or type(info.get('boot_id')) is not int or info['boot_id']!=args['expected_boot'] or info['link_filter_enabled'] is not False:
                        result=fail('manual_identity_or_filter_changed')
                    else:
                        reply=self.exchange({'cmd':'send','dst':args['dst'],'payload_hex':args['payload_hex']})
                        if not isinstance(reply,dict) or reply.get('cmd')!='send' or str(reply.get('node_id','')).lower()!=mac or type(reply.get('ok')) is not bool:
                            result=fail('board_reply_unverified')
                        elif reply['ok'] and (type(reply.get('origin_boot')) is not int or reply['origin_boot']!=args['expected_boot'] or str(reply.get('origin','')).lower()!=mac or str(reply.get('dst','')).lower()!=args['dst'].lower() or type(reply.get('packet_seq')) is not int or not 0<reply['packet_seq']<=0xffffffff):
                            result=fail('board_reply_unverified')
                        else:
                            result={'ok':reply['ok'],'reply':reply,'error':None if reply['ok'] else str(reply.get('error','board_rejected'))}
            except Exception:
                result=fail('board_result_unknown')
            self.db.execute('UPDATE requests SET result=? WHERE id=?',(json.dumps(result),rid));self.db.commit()
            return result
