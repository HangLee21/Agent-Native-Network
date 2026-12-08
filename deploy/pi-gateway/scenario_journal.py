"""Durable local journal for a future remote scenario executor.

No network or device operations occur here. A caller must exclusively own the
Pi control state directory before using recover_interrupted().
"""
import hashlib
import json
import re
import sqlite3

IDENT = re.compile(r'^[A-Za-z0-9_-]{8,96}$')


class ScenarioJournal:
    def __init__(self, path):
        self.db = sqlite3.connect(str(path), isolation_level=None, timeout=5)
        self.db.execute('PRAGMA synchronous=FULL')
        self.db.execute('CREATE TABLE IF NOT EXISTS runs (request_id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, '
                        'state TEXT NOT NULL, restoration TEXT NOT NULL, stop_requested INTEGER NOT NULL DEFAULT 0)')
        self.db.execute('CREATE TABLE IF NOT EXISTS events (request_id TEXT NOT NULL, seq INTEGER NOT NULL, '
                        'kind TEXT NOT NULL, value TEXT NOT NULL, PRIMARY KEY(request_id,seq))')
        self.db.execute('CREATE TABLE IF NOT EXISTS dispatches (request_id TEXT NOT NULL, packet_id TEXT NOT NULL, '
                        'flow_id TEXT NOT NULL, PRIMARY KEY(request_id,packet_id))')
        self.db.execute('CREATE UNIQUE INDEX IF NOT EXISTS dispatch_packet_unique ON dispatches(packet_id)')
        self.db.execute('CREATE TABLE IF NOT EXISTS delivery (request_id TEXT PRIMARY KEY, ack_seq INTEGER NOT NULL DEFAULT 0)')
        if 'public_seq' not in {r[1] for r in self.db.execute('PRAGMA table_info(delivery)')}:
            self.db.execute('ALTER TABLE delivery ADD COLUMN public_seq INTEGER NOT NULL DEFAULT 0')
        self.db.execute('CREATE TABLE IF NOT EXISTS claims (request_id TEXT PRIMARY KEY, claim_id TEXT NOT NULL, plan TEXT NOT NULL)')
        self.db.execute('CREATE TABLE IF NOT EXISTS resolutions (request_id TEXT PRIMARY KEY, evidence_ref TEXT NOT NULL, resolved_at_ms INTEGER NOT NULL)')

    def close(self):
        self.db.close()

    def _append(self, request_id, kind, value):
        seq = self.db.execute('SELECT COALESCE(MAX(seq),0)+1 FROM events WHERE request_id=?', (request_id,)).fetchone()[0]
        self.db.execute('INSERT INTO events(request_id,seq,kind,value) VALUES (?,?,?,?)', (request_id, seq, kind, value))
        return seq

    def reserve(self, request_id, body):
        if not isinstance(request_id, str) or not IDENT.fullmatch(request_id) or not isinstance(body, dict):
            raise ValueError('invalid scenario request')
        raw = json.dumps(body, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False)
        if len(raw.encode('ascii')) > 32768:
            raise ValueError('scenario request too large')
        fingerprint = hashlib.sha256(raw.encode('ascii')).hexdigest()
        self.db.execute('BEGIN IMMEDIATE')
        try:
            row = self.db.execute('SELECT fingerprint,state,restoration,stop_requested FROM runs WHERE request_id=?', (request_id,)).fetchone()
            if row:
                if row[0] != fingerprint: raise ValueError('request_id_content_conflict')
                result = {'created': False, 'state': row[1], 'restoration': row[2], 'stop_requested': bool(row[3])}
            else:
                active = self.db.execute("SELECT 1 FROM runs WHERE state NOT IN ('completed','stopped','failed_safe','resolved_unknown') LIMIT 1").fetchone()
                if active: raise ValueError('scenario_busy_or_recovery_required')
                self.db.execute("INSERT INTO runs(request_id,fingerprint,state,restoration) VALUES (?,?,'reserved','not_started')", (request_id, fingerprint))
                result = {'created': True, 'state': 'reserved', 'restoration': 'not_started', 'stop_requested': False}
            self.db.execute('COMMIT')
            return result
        except BaseException:
            self.db.execute('ROLLBACK')
            raise

    def request_stop(self, request_id):
        cur = self.db.execute("UPDATE runs SET stop_requested=1 WHERE request_id=? AND state IN ('reserved','running','stopping')", (request_id,))
        return cur.rowcount == 1

    def bind_claim(self, request_id, claim_id, plan):
        if not isinstance(claim_id, str) or not re.fullmatch(r'[0-9a-f]{64}', claim_id):
            raise ValueError('invalid claim')
        raw = json.dumps(plan, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False)
        self.db.execute('INSERT INTO claims(request_id,claim_id,plan) VALUES (?,?,?)', (request_id, claim_id, raw))

    def reserve_claim(self, request_id, claim_id, plan):
        """Atomically persist run identity, full plan and claim before side effects."""
        if not isinstance(request_id,str) or not IDENT.fullmatch(request_id) or not isinstance(plan,dict):
            raise ValueError('invalid scenario request')
        if not isinstance(claim_id,str) or not re.fullmatch(r'[0-9a-f]{64}',claim_id):
            raise ValueError('invalid claim')
        body={'run':plan,'claim_id':claim_id}
        raw=json.dumps(body,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False)
        if len(raw.encode('ascii'))>32768:raise ValueError('scenario request too large')
        fingerprint=hashlib.sha256(raw.encode('ascii')).hexdigest()
        plan_raw=json.dumps(plan,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False)
        self.db.execute('BEGIN IMMEDIATE')
        try:
            row=self.db.execute('SELECT fingerprint,state,restoration,stop_requested FROM runs WHERE request_id=?',(request_id,)).fetchone()
            if row:
                claim=self.db.execute('SELECT claim_id,plan FROM claims WHERE request_id=?',(request_id,)).fetchone()
                if row[0]!=fingerprint or claim!=(claim_id,plan_raw):raise ValueError('request_id_content_conflict_or_orphan')
                result={'created':False,'state':row[1],'restoration':row[2],'stop_requested':bool(row[3])}
            else:
                if self.db.execute("SELECT 1 FROM runs WHERE state NOT IN ('completed','stopped','failed_safe','resolved_unknown') LIMIT 1").fetchone():
                    raise ValueError('scenario_busy_or_recovery_required')
                self.db.execute("INSERT INTO runs(request_id,fingerprint,state,restoration) VALUES (?,?,'reserved','not_started')",(request_id,fingerprint))
                self.db.execute('INSERT INTO claims(request_id,claim_id,plan) VALUES(?,?,?)',(request_id,claim_id,plan_raw))
                result={'created':True,'state':'reserved','restoration':'not_started','stop_requested':False}
            self.db.execute('COMMIT');return result
        except BaseException:
            if self.db.in_transaction:self.db.execute('ROLLBACK')
            raise

    def claim_for(self, request_id):
        row = self.db.execute('SELECT claim_id FROM claims WHERE request_id=?', (request_id,)).fetchone()
        return row[0] if row else None

    def plan_for(self, request_id):
        row = self.db.execute('SELECT plan FROM claims WHERE request_id=?', (request_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def reserve_dispatch(self, request_id, packet_id, flow_id):
        """Persist a packet dispatch intent only while this run is running and not stopped.

        This local transaction is not a remote controller or radio barrier.
        """
        if (not isinstance(packet_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{8,96}', packet_id) or
                not isinstance(flow_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{8,64}', flow_id)):
            raise ValueError('invalid packet or flow identity')
        self.db.execute('BEGIN IMMEDIATE')
        try:
            row = self.db.execute('SELECT state,stop_requested FROM runs WHERE request_id=?', (request_id,)).fetchone()
            if not row or row[0] != 'running' or row[1]: raise ValueError('scenario_not_dispatchable')
            value = json.dumps({'packet_id': packet_id, 'flow_id': flow_id}, sort_keys=True, separators=(',', ':'))
            existing = self.db.execute('SELECT 1 FROM dispatches WHERE packet_id=?', (packet_id,)).fetchone()
            if existing: raise ValueError('dispatch_already_reserved')
            self.db.execute('INSERT INTO dispatches(request_id,packet_id,flow_id) VALUES (?,?,?)', (request_id, packet_id, flow_id))
            seq = self._append(request_id, 'dispatch_reserved', value)
            self.db.execute('COMMIT')
            return seq
        except BaseException:
            self.db.execute('ROLLBACK')
            raise

    def record(self, request_id, kind, value, *, state=None, restoration=None):
        allowed_states = {'running', 'stopping', 'completed', 'stopped', 'failed_safe', 'unknown'}
        allowed_restorations = {'not_started', 'armed', 'restoring', 'restored', 'not_required', 'unknown'}
        if (not isinstance(kind, str) or not re.fullmatch(r'[a-z_]{1,64}', kind) or not isinstance(value, dict)
                or 'seq' in value or 'kind' in value
                or state is not None and state not in allowed_states
                or restoration is not None and restoration not in allowed_restorations):
            raise ValueError('invalid scenario event')
        encoded = json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False)
        if len(encoded) > 32768: raise ValueError('scenario event too large')
        self.db.execute('BEGIN IMMEDIATE')
        try:
            current = self.db.execute('SELECT state,restoration FROM runs WHERE request_id=?', (request_id,)).fetchone()
            if not current: raise ValueError('unknown scenario')
            if current[0] in ('completed', 'stopped', 'failed_safe', 'unknown', 'resolved_unknown'):
                if current[0] == 'resolved_unknown': raise ValueError('scenario already resolved')
                if state is not None or restoration is not None or kind not in ('destination_received', 'board_received', 'destination_unknown'):
                    raise ValueError('scenario is final or requires recovery')
            new_state, new_restoration = state or current[0], restoration or current[1]
            if new_state in ('completed', 'stopped', 'failed_safe') and new_restoration not in ('restored', 'not_required'):
                raise ValueError('restoration_unconfirmed')
            self.db.execute('UPDATE runs SET state=?,restoration=? WHERE request_id=?', (new_state, new_restoration, request_id))
            seq = self._append(request_id, kind, encoded)
            self.db.execute('COMMIT')
            return seq
        except BaseException:
            self.db.execute('ROLLBACK')
            raise

    def recover_interrupted(self):
        self.db.execute('BEGIN IMMEDIATE')
        try:
            rows = self.db.execute("SELECT request_id FROM runs WHERE state IN ('reserved','running','stopping')").fetchall()
            for (rid,) in rows:
                self.db.execute("UPDATE runs SET state='unknown',restoration='unknown' WHERE request_id=?", (rid,))
                self._append(rid, 'process_interrupted', '{}')
                claim = self.db.execute('SELECT plan FROM claims WHERE request_id=?', (rid,)).fetchone()
                if claim:
                    plan = json.loads(claim[0])
                    events = [(kind, json.loads(value)) for kind, value in self.db.execute(
                        'SELECT kind,value FROM events WHERE request_id=?', (rid,))]
                    for flow in plan.get('flows', []):
                        if not any(kind in ('destination_received', 'board_received', 'destination_unknown', 'rejected', 'unknown') and
                                   value.get('flow_id') == flow.get('flow_id') for kind, value in events):
                            self._append(rid, 'unknown', json.dumps({'flow_id': flow['flow_id'],
                                'request_id': flow['request_id'], 'result': {'reason': 'process_interrupted'}}))
            self.db.execute('COMMIT')
            return len(rows)
        except BaseException:
            self.db.execute('ROLLBACK')
            raise

    def snapshot(self, request_id, after=0, limit=100):
        if type(after) is not int or after < 0 or type(limit) is not int or not 1 <= limit <= 256:
            raise ValueError('invalid event cursor')
        row = self.db.execute('SELECT state,restoration,stop_requested FROM runs WHERE request_id=?', (request_id,)).fetchone()
        if not row: return None
        events = [{'seq': seq, 'kind': kind, **json.loads(value)} for seq, kind, value in self.db.execute(
            'SELECT seq,kind,value FROM events WHERE request_id=? AND seq>? ORDER BY seq LIMIT ?', (request_id, after, limit))]
        return {'request_id': request_id, 'state': row[0], 'restoration': row[1], 'stop_requested': bool(row[2]), 'events': events}

    def next_delivery(self):
        row = self.db.execute('SELECT r.request_id, COALESCE(d.ack_seq,0) FROM runs r '
                              'LEFT JOIN delivery d ON d.request_id=r.request_id '
                              'WHERE EXISTS (SELECT 1 FROM events e WHERE e.request_id=r.request_id AND e.seq>COALESCE(d.ack_seq,0)) '
                              'ORDER BY r.rowid LIMIT 1').fetchone()
        if not row: return None
        snapshot = self.snapshot(row[0], after=row[1], limit=1)
        return snapshot, snapshot['events'][0]

    def next_public_cursor(self, request_id):
        row = self.db.execute('SELECT public_seq FROM delivery WHERE request_id=?', (request_id,)).fetchone()
        return (row[0] if row else 0) + 1

    def acknowledge(self, request_id, seq, public=False):
        self.db.execute('BEGIN IMMEDIATE')
        try:
            row = self.db.execute('SELECT ack_seq FROM delivery WHERE request_id=?', (request_id,)).fetchone()
            previous = row[0] if row else 0
            if type(seq) is not int or seq != previous + 1 or not self.db.execute(
                    'SELECT 1 FROM events WHERE request_id=? AND seq=?', (request_id, seq)).fetchone():
                raise ValueError('invalid event acknowledgement')
            self.db.execute('INSERT INTO delivery(request_id,ack_seq,public_seq) VALUES (?,?,?) '
                            'ON CONFLICT(request_id) DO UPDATE SET ack_seq=excluded.ack_seq,public_seq=delivery.public_seq+excluded.public_seq',
                            (request_id, seq, 1 if public else 0))
            self.db.execute('COMMIT')
        except BaseException:
            self.db.execute('ROLLBACK')
            raise

    def blocked(self):
        return self.db.execute("SELECT 1 FROM runs WHERE state NOT IN ('completed','stopped','failed_safe','resolved_unknown') LIMIT 1").fetchone() is not None

    def unknown_claim(self):
        row = self.db.execute("SELECT r.request_id,c.claim_id,c.plan FROM runs r LEFT JOIN claims c ON c.request_id=r.request_id "
                              "WHERE r.state='unknown' ORDER BY r.rowid LIMIT 1").fetchone()
        if not row: return None
        if row[1] is None: raise ValueError('unknown run without persisted claim')
        return row[0], row[1], json.loads(row[2])

    def apply_resolution(self, request_id, claim_id, plan, response):
        if (not isinstance(response, dict) or response.get('run_id') != request_id or response.get('resolved') is not True or
                response.get('state') != 'resolved_unknown' or not isinstance(response.get('evidence_ref'), str) or
                not response['evidence_ref'] or type(response.get('resolved_at_ms')) is not int or response['resolved_at_ms'] <= 0):
            raise ValueError('invalid resolution evidence')
        canonical = json.dumps(plan, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False)
        self.db.execute('BEGIN IMMEDIATE')
        try:
            row = self.db.execute('SELECT r.state,c.claim_id,c.plan FROM runs r JOIN claims c ON c.request_id=r.request_id WHERE r.request_id=?', (request_id,)).fetchone()
            if row is None or row[0] != 'unknown' or row[1] != claim_id or row[2] != canonical:
                raise ValueError('resolution identity mismatch')
            self.db.execute('INSERT INTO resolutions VALUES (?,?,?)', (request_id, response['evidence_ref'], response['resolved_at_ms']))
            self.db.execute("UPDATE runs SET state='resolved_unknown' WHERE request_id=?", (request_id,))
            seq = self._append(request_id, 'resolution_synchronized', json.dumps({'evidence_ref': response['evidence_ref'], 'resolved_at_ms': response['resolved_at_ms']}))
            self.db.execute('INSERT INTO delivery(request_id,ack_seq,public_seq) VALUES (?,?,0) '
                            'ON CONFLICT(request_id) DO UPDATE SET ack_seq=excluded.ack_seq', (request_id, seq))
            self.db.execute('COMMIT')
        except BaseException:
            self.db.execute('ROLLBACK')
            raise
