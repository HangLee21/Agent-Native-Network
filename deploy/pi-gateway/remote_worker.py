#!/usr/bin/env python3
"""Opt-in cloud control worker; durable claims, no repeat of device commands."""
import argparse
import http.client
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys
import time
from urllib.parse import urlsplit

from remote_execution import Adapters, ExecutionStore, validate
from node_monitor import NodeMonitor

IDENT = re.compile(r'^[A-Za-z0-9_-]{1,96}$')
BASE = '/api/v1/network/control'


class CloudError(RuntimeError):
    def __init__(self, status):
        super().__init__('control request rejected')
        self.status = status


def credentials(path):
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise ValueError('credentials must be private and owned by the running user')
    value = json.loads(path.read_text(encoding='utf-8'))
    if (not isinstance(value, dict) or set(value) != {'site_id', 'gateway_id', 'gateway_token'} or
            not all(isinstance(value[k], str) and IDENT.fullmatch(value[k]) for k in ('site_id', 'gateway_id')) or
            not isinstance(value['gateway_token'], str) or not re.fullmatch(r'[A-Za-z0-9_-]{32,128}', value['gateway_token'])):
        raise ValueError('invalid private credentials')
    return value


class Cloud:
    def __init__(self, url, token):
        p = urlsplit(url)
        if (not p.hostname or p.username or p.password or p.path not in ('', '/') or p.query or p.fragment or
                (p.scheme != 'https' and not (p.scheme == 'http' and p.hostname in ('127.0.0.1', 'localhost', '::1')))):
            raise ValueError('control server requires HTTPS or test loopback HTTP')
        self.scheme, self.host, self.port, self.token = p.scheme, p.hostname, p.port, token

    def post(self, path, body, timeout=8):
        cls = http.client.HTTPSConnection if self.scheme == 'https' else http.client.HTTPConnection
        conn = cls(self.host, self.port, timeout=timeout)
        try:
            data = json.dumps(body, separators=(',', ':')).encode()
            conn.request('POST', BASE+path, data, {'Content-Type': 'application/json', 'Authorization': 'Bearer '+self.token})
            response = conn.getresponse()
            raw = response.read(262145)
            if response.status != 200:
                raise CloudError(response.status)
            if len(raw) > 262144:
                raise ValueError('control response too large')
            value = json.loads(raw.decode('utf-8'))
            if not isinstance(value, dict): raise ValueError('invalid control response')
            return value
        finally:
            conn.close()


class Worker:
    def __init__(self, state_dir, identity, modes, cloud, adapters, monitor):
        self.identity, self.modes, self.cloud, self.adapters, self.monitor = identity, modes, cloud, adapters, monitor
        self.db = sqlite3.connect(str(state_dir/'remote-claims.sqlite'), isolation_level=None, timeout=5)
        self.db.execute('PRAGMA synchronous=FULL')
        self.db.execute('CREATE TABLE IF NOT EXISTS work (request_id TEXT PRIMARY KEY, claim_id TEXT NOT NULL, command TEXT NOT NULL, stage TEXT NOT NULL, result TEXT, report TEXT, due REAL)')
        self.executions = ExecutionStore(state_dir/'remote-executions.sqlite')
        self.executions.recover_inflight()
        # A previously claimed command has no independently verifiable expiry.
        # Never initiate it after a process restart, even if no device row exists.
        for rid, claim in self.db.execute("SELECT request_id,claim_id FROM work WHERE stage='execute'").fetchall():
            report = self.report(claim, 'unknown', 'process_interrupted_before_completion')
            self.db.execute("UPDATE work SET stage='report',report=? WHERE request_id=? AND stage='execute'", (json.dumps(report), rid))

    def close(self):
        self.executions.close();self.db.close()

    def report(self, claim, state, detail, source=None, receipt=None):
        return {'site_id': self.identity['site_id'], 'gateway_id': self.identity['gateway_id'],
                'claim_id': claim, 'state': state, 'detail': detail[:512], 'source': source, 'receipt': receipt}

    def step(self):
        item = self.db.execute("SELECT request_id,claim_id,command,stage,result,report,due FROM work WHERE stage != 'done' ORDER BY rowid LIMIT 1").fetchone()
        if not item:
            modes = self.adapters.available(self.modes)
            response = self.cloud.post('/gateways/'+self.identity['gateway_id']+'/poll?wait_ms=20000',
                                       {'site_id': self.identity['site_id'], 'capabilities': modes,
                                        'nodes': self.monitor.current(modes)}, timeout=28)
            command = response.get('command')
            if command is None: return
            if not isinstance(command, dict): raise ValueError('invalid claim')
            claim = command.get('claim_id')
            if not isinstance(claim, str) or not re.fullmatch(r'[0-9a-f]{64}', claim): raise ValueError('invalid claim')
            original = dict(command);original.pop('claim_id')
            validate(original, self.identity['site_id'], self.identity['gateway_id'])
            if original['transport'] not in self.modes: raise ValueError('unadvertised transport')
            self.db.execute('INSERT INTO work (request_id,claim_id,command,stage) VALUES (?,?,?,?)',
                            (original['request_id'], claim, json.dumps(original, sort_keys=True), 'execute'))
            return
        rid, claim, raw, stage, result_json, report_json, due = item
        command = json.loads(raw)
        if stage == 'execute':
            def checked_adapter(cmd):
                modes = self.adapters.available(self.modes)
                return self.adapters.execute(cmd, pre_dispatch=lambda: self.monitor.can_execute(cmd, modes))
            result = self.executions.execute(command, checked_adapter)
            state = {'source_accepted': 'submitted', 'submitted': 'submitted', 'rejected': 'failed', 'unknown': 'unknown'}[result['status']]
            detail = result.get('reason') or result['status']
            source = None
            if result['status'] == 'source_accepted':
                detail = 'source_accepted boot=%d seq=%d; destination unconfirmed' % (result['origin_boot'], result['packet_seq'])
                source = {'origin': command['src'], 'origin_boot': result['origin_boot'], 'seq': result['packet_seq'],
                          'dst': command['dst'], 'payload_hex': command['payload_hex']}
            elif result['status'] == 'submitted':
                detail = 'gateway_submitted id=%s; destination unconfirmed' % result['gateway_command_id']
            report = self.report(claim, state, detail, source)
            self.db.execute('UPDATE work SET stage=?,result=?,report=? WHERE request_id=?',
                            ('report', json.dumps(result), json.dumps(report), rid))
        elif stage == 'report':
            report = json.loads(report_json)
            ack = self.cloud.post('/commands/'+rid+'/result', report)
            if ack.get('request_id') != rid or ack.get('state') != report['state']:
                raise ValueError('result acknowledgement mismatch')
            if report['state'] == 'submitted':
                self.db.execute('UPDATE work SET stage=?,due=? WHERE request_id=?', ('observe', time.time()+10, rid))
            else:
                self.db.execute('UPDATE work SET stage=? WHERE request_id=?', ('done', rid))
        elif stage == 'observe' and time.time() >= due:
            result = json.loads(result_json)
            receipt = self.adapters.destination_receipt(command, result)
            detail = 'destination_recorded' if receipt else 'destination_unconfirmed'
            if not receipt and command['transport'] == 'lora':
                detail = self.adapters.lora_feedback(result)
            report = self.report(claim, 'received' if receipt else 'unknown',
                                 detail, receipt=receipt)
            self.db.execute('UPDATE work SET stage=?,report=? WHERE request_id=?', ('report', json.dumps(report), rid))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True)
    a = parser.parse_args()
    try:
        config = json.loads(a.config.read_text(encoding='utf-8'))
        identity = credentials(Path(config['credentials_file']))
        state = Path(config['state_dir'])
        if not state.is_absolute(): raise ValueError('state_dir must be absolute')
        state.mkdir(parents=True, exist_ok=True, mode=0o700)
        state_info = state.lstat()
        if not stat.S_ISDIR(state_info.st_mode) or state_info.st_uid != os.getuid() or state_info.st_mode & 0o077:
            raise ValueError('state directory must be private and owned by running user')
        modes = config.get('capabilities')
        if not isinstance(modes, list) or len(set(modes)) != len(modes) or not set(modes) <= {'lora','tailscale'}:
            raise ValueError('invalid capabilities')
        lock = os.open(str(state/'remote-control.lock'), os.O_CREAT | os.O_RDWR, 0o600)
        import fcntl
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        cloud = Cloud(config['server_url'], identity['gateway_token'])
        monitor = NodeMonitor(config);monitor.start()
        worker = Worker(state, identity, modes, cloud, Adapters(config), monitor)
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, ImportError) as exc:
        print('remote control unavailable: '+type(exc).__name__, file=sys.stderr);return 2
    try:
        while True:
            try: worker.step()
            except CloudError as exc: print('remote control retry: HTTP %d' % exc.status, flush=True)
            except Exception as exc: print('remote control retry: '+type(exc).__name__, flush=True)
            time.sleep(2)
    except KeyboardInterrupt:
        return 0
    finally:
        worker.close();monitor.close();os.close(lock)


if __name__ == '__main__':
    raise SystemExit(main())
