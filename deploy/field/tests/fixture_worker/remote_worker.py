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
import threading
import uuid
from urllib.parse import urlsplit

from remote_execution import Adapters, ExecutionStore, validate
from node_monitor import NodeMonitor
from packet_event_evidence import board_receipt
from scenario_journal import ScenarioJournal
from two_source_once import execute as execute_dual, commands as dual_commands
from dual_cloud import DualCloud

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


def demo_identity(config, state):
    site = config.get('site_id')
    if not isinstance(site, str) or not IDENT.fullmatch(site):
        raise ValueError('invalid demo site')
    selected = config.get('gateway_id')
    if selected is not None and (not isinstance(selected, str) or not IDENT.fullmatch(selected)):
        raise ValueError('invalid configured demo gateway id')
    path = state / 'demo-gateway-id'
    binding = state / 'demo-identity.json'
    if binding.exists() and not path.exists():
        raise ValueError('retained demo gateway id is missing')
    if not binding.exists() and any((state / name).exists() for name in ('remote-claims.sqlite', 'remote-executions.sqlite')):
        raise ValueError('existing control state has no verified demo identity binding')
    try:
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        pass
    else:
        with os.fdopen(fd, 'w', encoding='ascii') as out:
            out.write(selected if selected is not None else 'gw_' + uuid.uuid4().hex)
            out.flush()
            os.fsync(out.fileno())
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError('invalid demo identity file')
    gateway = path.read_text(encoding='ascii').strip()
    if not IDENT.fullmatch(gateway):
        raise ValueError('invalid demo gateway id')
    if selected is not None and selected != gateway:
        raise ValueError('configured gateway does not match retained demo identity')
    try:
        fd = os.open(str(binding), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        pass
    else:
        with os.fdopen(fd, 'w', encoding='ascii') as out:
            json.dump({'site_id': site, 'gateway_id': gateway}, out, separators=(',', ':'))
            out.flush()
            os.fsync(out.fileno())
    info = binding.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError('invalid demo identity binding file')
    if json.loads(binding.read_text(encoding='ascii')) != {'site_id': site, 'gateway_id': gateway}:
        raise ValueError('site or gateway differs from retained control state')
    return {'site_id': site, 'gateway_id': gateway, 'gateway_token': ''}


class Cloud:
    def __init__(self, url, token, allow_demo_http=False):
        p = urlsplit(url)
        if (not p.hostname or p.username or p.password or p.path not in ('', '/') or p.query or p.fragment or
                (p.scheme != 'https' and not (p.scheme == 'http' and (allow_demo_http is True or p.hostname in ('127.0.0.1', 'localhost', '::1'))))):
            raise ValueError('control server requires HTTPS or test loopback HTTP')
        self.scheme, self.host, self.port, self.token = p.scheme, p.hostname, p.port, token

    def post(self, path, body, timeout=8):
        cls = http.client.HTTPSConnection if self.scheme == 'https' else http.client.HTTPConnection
        conn = cls(self.host, self.port, timeout=timeout)
        try:
            data = json.dumps(body, separators=(',', ':')).encode()
            headers = {'Content-Type': 'application/json'}
            if self.token:
                headers['Authorization'] = 'Bearer '+self.token
            conn.request('POST', BASE+path, data, headers)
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
    def __init__(self, state_dir, identity, modes, cloud, adapters, monitor, run_channel=None, stage_channel=None, stage_client=None):
        self.identity, self.modes, self.cloud, self.adapters, self.monitor = identity, modes, cloud, adapters, monitor
        self.run_channel=run_channel
        if (stage_channel is None) != (stage_client is None): raise ValueError('stage channel and client required together')
        if stage_channel is not None and getattr(stage_channel, 'simulation_only', False) is not True:
            raise ValueError('stage integration is simulation only')
        self.stage_channel, self.stage_client, self.state_dir = stage_channel, stage_client, Path(state_dir)
        self.stage_thread, self.stage_stop, self.stage_identity = None, None, None
        self.scenarios=ScenarioJournal(Path(state_dir)/'remote-scenarios.sqlite')
        self.scenarios.recover_interrupted()
        self.observe_timing = {}
        self.db = sqlite3.connect(str(state_dir/'remote-claims.sqlite'), isolation_level=None, timeout=5)
        self.db.execute('PRAGMA synchronous=FULL')
        self.db.execute('CREATE TABLE IF NOT EXISTS work (request_id TEXT PRIMARY KEY, claim_id TEXT NOT NULL, command TEXT NOT NULL, stage TEXT NOT NULL, result TEXT, report TEXT, due REAL)')
        columns={row[1] for row in self.db.execute('PRAGMA table_info(work)')}
        if 'observe_deadline' not in columns:
            self.db.execute('ALTER TABLE work ADD COLUMN observe_deadline REAL')
        if 'observe_attempts' not in columns:
            self.db.execute('ALTER TABLE work ADD COLUMN observe_attempts INTEGER NOT NULL DEFAULT 0')
        self.db.execute('CREATE TABLE IF NOT EXISTS rx_journal_evidence (request_id TEXT PRIMARY KEY, evidence TEXT NOT NULL)')
        self.db.execute('CREATE TABLE IF NOT EXISTS pending_dual_claim (run_id TEXT PRIMARY KEY, claim_id TEXT NOT NULL, plan TEXT NOT NULL)')
        # A dual claim saved outside the execution guard must never be launched
        # after restart. Move it into the existing unknown/audit journal first.
        for rid, claim, raw in self.db.execute('SELECT run_id,claim_id,plan FROM pending_dual_claim').fetchall():
            self.scenarios.reserve_claim(rid, claim, json.loads(raw))
            self.scenarios.recover_interrupted()
            self.db.execute('DELETE FROM pending_dual_claim WHERE run_id=?', (rid,))
        self.executions = ExecutionStore(state_dir/'remote-executions.sqlite')
        self.executions.recover_inflight()
        # A previously claimed command has no independently verifiable expiry.
        # Never initiate it after a process restart, even if no device row exists.
        for rid, claim in self.db.execute("SELECT request_id,claim_id FROM work WHERE stage='execute'").fetchall():
            report = self.report(claim, 'unknown', 'process_interrupted_before_completion')
            self.db.execute("UPDATE work SET stage='report',report=? WHERE request_id=? AND stage='execute'", (json.dumps(report), rid))
        # A monotonic deadline cannot be reconstructed safely across restart.
        # No old observation or command is repeated; finish it as unknown.
        for rid, claim in self.db.execute("SELECT request_id,claim_id FROM work WHERE stage='observe'").fetchall():
            report=self.report(claim,'unknown','observation_interrupted_by_restart')
            self.db.execute("UPDATE work SET stage='report',report=? WHERE request_id=? AND stage='observe'",(json.dumps(report),rid))

    def close(self):
        if self.stage_thread and self.stage_thread.is_alive():
            self.stage_stop.set()
            self.stage_thread.join()
        self.scenarios.close();self.executions.close();self.db.close()

    def report(self, claim, state, detail, source=None, receipt=None):
        return {'site_id': self.identity['site_id'], 'gateway_id': self.identity['gateway_id'],
                'claim_id': claim, 'state': state, 'detail': detail[:512], 'source': source, 'receipt': receipt}

    def start_stage(self, run, claim_id):
        from safe_stage import execute as execute_stage, unpack_run
        if getattr(self.stage_client, 'simulation_only', False) is not True:
            raise ValueError('simulation stage requires fake controller')
        body = unpack_run(run, self.identity)
        if not isinstance(claim_id, str) or not re.fullmatch(r'[0-9a-f]{64}', claim_id): raise ValueError('invalid stage claim')
        from stage_plan import compile_plan
        compile_plan(body['plan'], self.stage_client.nodes)
        rid = run['run_id']
        reservation = self.scenarios.reserve_claim(rid, claim_id, run)
        if not reservation['created']: return
        self.stage_stop = threading.Event(); self.stage_identity = (rid, claim_id)
        def run_stage():
            journal = ScenarioJournal(self.state_dir/'remote-scenarios.sqlite')
            store = ExecutionStore(self.state_dir/'remote-executions.sqlite')
            try:
                def checkpoint(seq):
                    while not self.stage_stop.wait(.02):
                        if journal.acknowledged(rid, seq): return True
                    return False
                def reserve(packet_id, phase):
                    return self.stage_channel.reserve(self.identity, rid, claim_id, run, packet_id, phase)
                execute_stage(rid, body, self.stage_client, journal, store, self.stage_stop,
                              checkpoint=checkpoint if hasattr(self.stage_channel, 'reserve') else None,
                              reserve_remote=reserve if hasattr(self.stage_channel, 'reserve') else None)
            except Exception:
                journal.recover_interrupted()
            finally:
                store.close(); journal.close()
        self.stage_thread = threading.Thread(target=run_stage, name='simulated-stage-run', daemon=True)
        self.stage_thread.start()

    def idle_for_poll(self):
        """Read-only check; a returned claim must still be guarded before use."""
        return (not self.db.execute("SELECT 1 FROM work WHERE stage!='done' LIMIT 1").fetchone()
                and not self.db.execute('SELECT 1 FROM pending_dual_claim LIMIT 1').fetchone()
                and self.stage_channel is None
                and not (self.stage_thread and self.stage_thread.is_alive())
                and not self.scenarios.blocked() and not self.scenarios.next_delivery())

    def poll_single(self, *, wait_ms=20000):
        """Only claim and persist a single command; never call a device here."""
        modes = self.adapters.available(self.modes)
        response = self.cloud.post('/gateways/'+self.identity['gateway_id']+'/poll?wait_ms='+str(wait_ms),
                                   {'site_id': self.identity['site_id'], 'capabilities': modes,
                                    'nodes': self.monitor.current(modes)}, timeout=28)
        command = response.get('command')
        if command is None: return False
        if not isinstance(command, dict): raise ValueError('invalid claim')
        claim = command.get('claim_id')
        if not isinstance(claim, str) or not re.fullmatch(r'[0-9a-f]{64}', claim): raise ValueError('invalid claim')
        original = dict(command);original.pop('claim_id')
        validate(original, self.identity['site_id'], self.identity['gateway_id'])
        if original['transport'] not in self.modes: raise ValueError('unadvertised transport')
        self.db.execute('INSERT INTO work (request_id,claim_id,command,stage) VALUES (?,?,?,?)',
                        (original['request_id'], claim, json.dumps(original, sort_keys=True), 'execute'))
        return True

    def poll_idle(self):
        """Claim only; dual and single device dispatch require a later guard."""
        modes = self.adapters.available(self.modes)
        if self.run_channel is not None:
            # Refresh server-side node ages immediately before dual-run eligibility.
            # This poll may claim a single command, which must be persisted first.
            if self.poll_single(wait_ms=0): return
            offered = self.run_channel.poll(self.identity, modes, self.monitor.current(modes))
            if offered is not None:
                if 'tailscale' not in modes or not isinstance(offered, dict) or set(offered) != {'run', 'claim_id'}:
                    raise ValueError('invalid dual claim')
                plan, claim = offered['run'], offered['claim_id']
                dual_commands(plan, self.identity)
                if not isinstance(claim, str) or not re.fullmatch(r'[0-9a-f]{64}', claim):
                    raise ValueError('invalid dual claim')
                self.db.execute('INSERT INTO pending_dual_claim(run_id,claim_id,plan) VALUES (?,?,?)',
                                (plan['run_id'], claim, json.dumps(plan, sort_keys=True)))
                return
        self.poll_single()

    def step(self, *, defer_single_poll=False):
        item = self.db.execute("SELECT request_id,claim_id,command,stage,result,report,due,observe_deadline,observe_attempts FROM work WHERE stage != 'done' ORDER BY rowid LIMIT 1").fetchone()
        if not item:
            modes = self.adapters.available(self.modes)
            deferred = self.db.execute('SELECT run_id,claim_id,plan FROM pending_dual_claim ORDER BY rowid LIMIT 1').fetchone()
            if deferred:
                rid, claim, raw = deferred
                execute_dual(json.loads(raw), claim, self.identity, self.scenarios, self.adapters, self.monitor, self.executions)
                self.db.execute('DELETE FROM pending_dual_claim WHERE run_id=?', (rid,))
                return
            if self.stage_thread and self.stage_thread.is_alive():
                try:
                    if self.stage_channel.stop_requested(self.identity, *self.stage_identity): self.stage_stop.set()
                except Exception:
                    self.stage_stop.set()
                    raise
            unknown=self.scenarios.unknown_claim()
            if unknown:
                rid,claim,plan=unknown
                channel = self.stage_channel if plan.get('kind') == 'safe_stage_v1' else self.run_channel
                if channel is None:return
                response=channel.resolution(self.identity,rid,claim,plan)
                if not isinstance(response,dict) or response.get('run_id')!=rid or type(response.get('resolved')) is not bool:
                    raise ValueError('invalid resolution response')
                if response['resolved']:
                    if plan.get('kind') != 'safe_stage_v1':
                        self.executions.retire_batch([cmd for _,cmd in dual_commands(plan,self.identity)],rid)
                    self.scenarios.apply_resolution(rid,claim,plan,response)
                    return
            delivery=self.scenarios.next_delivery()
            if delivery:
                snapshot,event=delivery
                plan = self.scenarios.plan_for(snapshot['request_id'])
                channel = self.stage_channel if plan and plan.get('kind') == 'safe_stage_v1' else self.run_channel
                if channel is None:return
                claim=self.scenarios.claim_for(snapshot['request_id'])
                if claim is None:raise ValueError('scenario claim unavailable')
                public=channel.event(self.identity,snapshot,event,claim,self.scenarios.next_public_cursor(snapshot['request_id']))
                if type(public) is not bool:raise ValueError('invalid channel event result')
                self.scenarios.acknowledge(snapshot['request_id'],event['seq'],public=public)
                return
            if self.scenarios.blocked():return
            if self.stage_channel is not None and (not self.stage_thread or not self.stage_thread.is_alive()):
                offered = self.stage_channel.poll(self.identity, modes, self.monitor.current(modes))
                if offered is not None:
                    if not isinstance(offered,dict) or set(offered)!={'run','claim_id'}: raise ValueError('invalid stage claim')
                    self.start_stage(offered['run'], offered['claim_id'])
                    return
            if defer_single_poll:
                return 'idle_poll_due'
            if self.run_channel is not None:
                offered=self.run_channel.poll(self.identity,modes,self.monitor.current(modes))
                if offered is not None:
                    if 'tailscale' not in modes or not isinstance(offered,dict) or set(offered)!={'run','claim_id'}:
                        raise ValueError('invalid dual claim')
                    execute_dual(offered['run'],offered['claim_id'],self.identity,self.scenarios,self.adapters,self.monitor,self.executions)
                    return
            self.poll_single()
            return
        rid, claim, raw, stage, result_json, report_json, due, observe_deadline, observe_attempts = item
        command = json.loads(raw)
        if stage == 'execute':
            if self.scenarios.blocked() or self.scenarios.next_delivery() is not None:
                report=self.report(claim,'unknown','scenario_unresolved_before_dispatch')
                self.db.execute('UPDATE work SET stage=?,report=? WHERE request_id=?',('report',json.dumps(report),rid))
                return
            def checked_adapter(cmd):
                modes = self.adapters.available(self.modes)
                return self.adapters.execute(cmd, pre_dispatch=lambda: self.monitor.can_execute(cmd, modes))
            try:result = self.executions.execute(command, checked_adapter)
            except ValueError:result={'status':'rejected','reason':'request_identity_conflict'}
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
                now=time.time();mono=time.monotonic()
                self.db.execute('UPDATE work SET stage=?,due=?,observe_deadline=?,observe_attempts=0 WHERE request_id=?', ('observe', now+2, now+60, rid))
                self.observe_timing[rid]=(now,mono,mono+60)
            else:
                self.db.execute('UPDATE work SET stage=? WHERE request_id=?', ('done', rid))
        elif stage == 'observe':
            now=time.time();mono=time.monotonic();timing=self.observe_timing.get(rid)
            if (timing is None or observe_deadline is None or due is None or
                    now < timing[0] or now-timing[0]+0.5 < mono-timing[1] or
                    now >= observe_deadline or mono >= timing[2] or observe_attempts >= 4):
                report=self.report(claim,'unknown','observation_budget_expired_or_clock_unverified')
                self.db.execute('UPDATE work SET stage=?,report=? WHERE request_id=?',('report',json.dumps(report),rid))
                self.observe_timing.pop(rid,None)
                return
            if now < due:return
            attempt=observe_attempts+1
            # Reserve and durably commit before starting any read-only SSH.
            reservation=self.db.execute("UPDATE work SET observe_attempts=? WHERE request_id=? AND stage='observe' AND observe_attempts=?",(attempt,rid,observe_attempts))
            if reservation.rowcount != 1:raise ValueError('observation reservation changed')
            result = json.loads(result_json)
            diag={}
            receipt = self.adapters.destination_receipt(command, result, diagnostics=diag,deadline=timing[2])
            reason=diag.get('reason','cache_read_unavailable')
            print('destination observation: %s attempt=%d' % (reason,attempt),flush=True)
            if not receipt and command['transport']=='tailscale' and diag.get('retryable') is True:
                saved=self.db.execute('SELECT evidence FROM rx_journal_evidence WHERE request_id=?',(rid,)).fetchone()
                if saved is None:
                    evidence,journal_reason=self.adapters.journal_observation(command,result,deadline=timing[2])
                    print('journal observation: %s' % journal_reason,flush=True)
                else:
                    evidence=json.loads(saved[0])
                if evidence is not None:
                    source={'origin':command['src'],'origin_boot':result.get('origin_boot'),'seq':result.get('packet_seq'),
                            'dst':command['dst'],'payload_hex':command['payload_hex']}
                    journal_receipt=board_receipt(evidence,source,command['dst'])
                    if journal_receipt is None:raise ValueError('journal evidence invalid')
                    self.db.execute('INSERT OR IGNORE INTO rx_journal_evidence(request_id,evidence) VALUES (?,?)',
                                    (rid,json.dumps(evidence,sort_keys=True)))
                    journal_report=self.report(claim,'board_received','destination_rx_local',receipt=journal_receipt)
                    self.db.execute('UPDATE work SET stage=?,report=? WHERE request_id=?',('report',json.dumps(journal_report),rid))
                    self.observe_timing.pop(rid,None)
                    return
            if (not receipt and command['transport'] in ('tailscale','lora') and diag.get('retryable') is True and
                    observe_deadline is not None and time.time()<observe_deadline and attempt<4):
                self.db.execute('UPDATE work SET due=? WHERE request_id=?',
                                (time.time()+3,rid))
                return
            detail = 'destination_recorded' if receipt else 'destination_unconfirmed:'+reason
            if not receipt and command['transport'] == 'lora':
                detail = self.adapters.lora_feedback(result)
            report = self.report(claim, 'received' if receipt else 'unknown',
                                 detail, receipt=receipt)
            self.db.execute('UPDATE work SET stage=?,report=? WHERE request_id=?', ('report', json.dumps(report), rid))
            self.observe_timing.pop(rid,None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True)
    a = parser.parse_args()
    try:
        config = json.loads(a.config.read_text(encoding='utf-8'))
        demo = config.get('demo_http', False)
        if type(demo) is not bool:
            raise ValueError('demo_http must be boolean')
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
        identity = demo_identity(config, state) if demo else credentials(Path(config['credentials_file']))
        cloud = Cloud(config['server_url'], identity['gateway_token'], allow_demo_http=demo)
        monitor = NodeMonitor(config);monitor.start()
        dual_enabled=config.get('two_source_once_enabled',False)
        if type(dual_enabled) is not bool:raise ValueError('invalid dual run setting')
        worker = Worker(state, identity, modes, cloud, Adapters(config), monitor,
                        run_channel=DualCloud(cloud) if dual_enabled else None)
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
