"""Durable observed business packets. Read-only collection; no device control."""
import hashlib
import json
import re
import sqlite3
import threading
import time
from pathlib import Path

KINDS = ('source_admitted', 'source_submitted', 'destination_received', 'relay_received', 'relay_submitted')
MAC = re.compile(r'^(?:[0-9a-f]{2}:){5}[0-9a-f]{2}$')
MAX_PAYLOAD = 160


def _payload(value):
    if not isinstance(value, str) or len(value) % 2 or not re.fullmatch(r'[0-9a-fA-F]*', value):
        raise ValueError('payload_hex must contain complete bytes')
    raw = bytes.fromhex(value)
    if len(raw) > MAX_PAYLOAD:
        raise ValueError('payload exceeds 160 bytes')
    return raw


def _int(value, name, minimum=0):
    if type(value) is not int or value < minimum:
        raise ValueError(name + ' must be an integer >= ' + str(minimum))
    return value


class PacketStore:
    """One row per observed direction/kind. Identity is (origin, boot, seq); observers are separate rows."""

    def __init__(self, path, retention_days=30, max_rows=2_000_000, *, require_existing=False):
        self.path = Path(path)
        if not require_existing:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self.retention_ms = int(retention_days) * 86400000
        self.max_rows = int(max_rows)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(self.path.resolve().as_uri() + '?mode=rw' if require_existing else str(self.path),
                                  check_same_thread=False, uri=require_existing)
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('PRAGMA synchronous=NORMAL')
        self.db.execute('PRAGMA foreign_keys=ON')
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS packets (
                packet_id TEXT PRIMARY KEY,
                origin TEXT NOT NULL, origin_boot INTEGER NOT NULL, seq INTEGER NOT NULL,
                dst TEXT NOT NULL, kind TEXT NOT NULL,
                payload BLOB NOT NULL, payload_sha256 TEXT NOT NULL, payload_bytes INTEGER NOT NULL,
                segment INTEGER, record_at_ms INTEGER, observed_at INTEGER NOT NULL,
                observer_node TEXT NOT NULL, native_cursor INTEGER NOT NULL,
                source TEXT NOT NULL, gap_before INTEGER NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS packet_identity ON packets(origin,origin_boot,seq);
            CREATE INDEX IF NOT EXISTS packet_observed ON packets(observed_at,packet_id);
            CREATE INDEX IF NOT EXISTS packet_observer ON packets(observer_node,origin_boot,native_cursor);
            CREATE TABLE IF NOT EXISTS upload_outbox (
                packet_id TEXT PRIMARY KEY REFERENCES packets(packet_id) ON DELETE CASCADE,
                attempts INTEGER NOT NULL DEFAULT 0,
                next_try_at INTEGER NOT NULL DEFAULT 0,
                uploaded_at INTEGER,
                last_error TEXT
            );
            CREATE TABLE IF NOT EXISTS injections (
                request_id TEXT PRIMARY KEY,
                origin TEXT NOT NULL, dst TEXT NOT NULL,
                payload_sha256 TEXT NOT NULL, payload_bytes INTEGER NOT NULL,
                packet_seq INTEGER, origin_boot INTEGER,
                sent_at INTEGER NOT NULL, status TEXT NOT NULL, error TEXT
            );
            CREATE TABLE IF NOT EXISTS injection_guard (
                request_id TEXT PRIMARY KEY, origin TEXT NOT NULL, dst TEXT NOT NULL,
                payload_sha256 TEXT NOT NULL, payload_bytes INTEGER NOT NULL,
                stage TEXT NOT NULL, result_json TEXT, error TEXT, created_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS capture_state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        ''')
        self.db.commit()
        self.seen = self.inserted = self.duplicates = self.gaps = 0
        self.cursors = {}

    def add(self, record, observer_node, observed_at=None, source='board_RAM'):
        """Insert one board record. Never invents payloads or missing rows."""
        if not isinstance(record, dict):
            raise ValueError('record must be an object')
        observer = str(observer_node).lower()
        origin = str(record.get('origin', '')).lower()
        dst = str(record.get('dst', '')).lower()
        kind = record.get('kind')
        if not MAC.fullmatch(observer) or not MAC.fullmatch(origin) or not MAC.fullmatch(dst):
            raise ValueError('observer/origin/dst must be canonical MACs')
        if kind not in KINDS:
            raise ValueError('unknown packet kind')
        boot = _int(record.get('origin_boot'), 'origin_boot', 1)
        seq = _int(record.get('seq'), 'seq', 1)
        cursor = _int(record.get('record_cursor', record.get('cursor', 0)), 'record_cursor')
        raw = _payload(record.get('payload_hex', ''))
        if not raw:
            return False
        observed = int(observed_at if observed_at is not None else time.time() * 1000)
        digest = hashlib.sha256(raw).hexdigest()
        packet_id = hashlib.sha256('\x1f'.join((observer, str(boot), origin, str(seq), kind, dst, digest)).encode()).hexdigest()
        key = (observer, boot)
        previous = self.cursors.get(key)
        gap = max(0, cursor - previous - 1) if previous is not None and cursor > previous else 0
        self.cursors[key] = max(previous or 0, cursor)
        with self.lock:
            self.seen += 1
            self.gaps += gap
            row = self.db.execute('SELECT 1 FROM packets WHERE packet_id=?', (packet_id,)).fetchone()
            if row:
                self.duplicates += 1
                return False
            segment = record.get('segment')
            at_ms = record.get('at_ms')
            self.db.execute('''INSERT INTO packets(packet_id,origin,origin_boot,seq,dst,kind,payload,payload_sha256,
                payload_bytes,segment,record_at_ms,observed_at,observer_node,native_cursor,source,gap_before)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                (packet_id, origin, boot, seq, dst, kind, sqlite3.Binary(raw), digest, len(raw),
                 segment if type(segment) is int else None, at_ms if type(at_ms) is int else None,
                 observed, observer, cursor, source, gap))
            self.db.execute('INSERT OR IGNORE INTO upload_outbox(packet_id) VALUES(?)', (packet_id,))
            self.db.commit()
            self.inserted += 1
            return True

    def _summary(self, row):
        keys = ('packet_id', 'origin', 'origin_boot', 'seq', 'dst', 'kind', 'payload_bytes',
                'payload_sha256', 'segment', 'record_at_ms', 'observed_at', 'observer_node', 'gap_before')
        return dict(zip(keys, row))

    def query(self, after_observed=0, after_id='', limit=100, origin=None, dst=None, kind=None):
        if type(limit) is not int or not 1 <= limit <= 500:
            raise ValueError('limit must be 1..500')
        # Historical pc_injection rows describe a PC action, never a board observation.
        clauses, params = ["source <> 'pc_injection'"], []
        if after_observed or after_id:
            clauses.append('(observed_at > ? OR (observed_at = ? AND packet_id > ?))')
            params += [int(after_observed), int(after_observed), str(after_id)]
        for column, value, name in (('origin', origin, 'origin'), ('dst', dst, 'dst'), ('kind', kind, 'kind')):
            if value:
                if name == 'kind' and value not in KINDS:
                    raise ValueError('unknown kind')
                clauses.append(column + '=?')
                params.append(str(value).lower() if name != 'kind' else value)
        where = (' WHERE ' + ' AND '.join(clauses)) if clauses else ''
        with self.lock:
            rows = self.db.execute('''SELECT packet_id,origin,origin_boot,seq,dst,kind,payload_bytes,payload_sha256,
                segment,record_at_ms,observed_at,observer_node,gap_before FROM packets''' + where +
                ' ORDER BY observed_at,packet_id LIMIT ?', params + [limit]).fetchall()
        items = [self._summary(row) for row in rows]
        return dict(items=items, next=dict(observed_at=items[-1]['observed_at'], packet_id=items[-1]['packet_id']) if items else None)

    def detail(self, packet_id):
        with self.lock:
            row = self.db.execute('''SELECT packet_id,origin,origin_boot,seq,dst,kind,payload,payload_sha256,
                payload_bytes,segment,record_at_ms,observed_at,observer_node,native_cursor,source,gap_before
                FROM packets WHERE packet_id=?''', (packet_id,)).fetchone()
        if not row:
            return None
        keys = ('packet_id', 'origin', 'origin_boot', 'seq', 'dst', 'kind', 'payload', 'payload_sha256',
                'payload_bytes', 'segment', 'record_at_ms', 'observed_at', 'observer_node', 'native_cursor',
                'source', 'gap_before')
        value = dict(zip(keys, row))
        value['payload_hex'] = bytes(value.pop('payload')).hex()
        return value

    def hops(self, packet_id):
        """Rows sharing the business identity, ordered by observation time."""
        with self.lock:
            identity = self.db.execute("SELECT origin,origin_boot,seq FROM packets WHERE packet_id=? AND source <> 'pc_injection'", (packet_id,)).fetchone()
            if not identity:
                return None
            rows = self.db.execute('''SELECT packet_id,origin,origin_boot,seq,dst,kind,payload_bytes,payload_sha256,
                segment,record_at_ms,observed_at,observer_node,gap_before FROM packets
                WHERE origin=? AND origin_boot=? AND seq=? AND source <> 'pc_injection' ORDER BY observed_at,packet_id''', identity).fetchall()
        return [self._summary(row) for row in rows]

    def record_injection(self, request_id, origin, dst, payload_sha256, payload_bytes, packet_seq, origin_boot, status, error=None):
        with self.lock:
            self.db.execute('''INSERT OR REPLACE INTO injections(request_id,origin,dst,payload_sha256,payload_bytes,
                packet_seq,origin_boot,sent_at,status,error) VALUES(?,?,?,?,?,?,?,?,?,?)''',
                (request_id, origin, dst, payload_sha256, payload_bytes, packet_seq, origin_boot,
                 int(time.time() * 1000), status, error))
            self.db.commit()

    def claim_injection(self, request_id, origin, dst, digest, payload_bytes):
        """Reserve before any device action; even a crash cannot cause automatic resubmission."""
        with self.lock:
            old = self.db.execute('SELECT 1 FROM injections WHERE request_id=?', (request_id,)).fetchone()
            row = self.db.execute('SELECT origin,dst,payload_sha256,payload_bytes,stage,result_json,error,created_at FROM injection_guard WHERE request_id=?', (request_id,)).fetchone()
            if row:
                if row[:4] != (origin,dst,digest,payload_bytes): return 'conflict', None
                return 'existing', dict(stage=row[4], result=json.loads(row[5]) if row[5] else None, error=row[6], created_at=row[7])
            if old: return 'legacy', None
            self.db.execute('INSERT INTO injection_guard VALUES(?,?,?,?,?,?,?,?,?)',
                (request_id,origin,dst,digest,payload_bytes,'pending',None,None,int(time.time()*1000)))
            self.db.commit()
            return 'claimed', None

    def finish_injection(self, request_id, result=None, error=None):
        with self.lock:
            row = self.db.execute('SELECT origin,dst,payload_sha256,payload_bytes,created_at FROM injection_guard WHERE request_id=?', (request_id,)).fetchone()
            if row is None: raise ValueError('injection not reserved')
            stage = 'completed' if result is not None else 'unknown'
            self.db.execute('UPDATE injection_guard SET stage=?,result_json=?,error=? WHERE request_id=?',
                (stage, json.dumps(result,ensure_ascii=False) if result is not None else None, str(error)[:400] if error else None, request_id))
            if result is not None:
                self.db.execute('INSERT INTO injections VALUES(?,?,?,?,?,?,?,?,?,?)',
                    (request_id,row[0],row[1],row[2],row[3],result.get('seq'),result.get('origin_boot'),row[4],'sent',None))
            self.db.commit()

    def injection(self, request_id):
        with self.lock:
            row = self.db.execute('''SELECT request_id,origin,dst,payload_sha256,payload_bytes,packet_seq,
                origin_boot,sent_at,status,error FROM injections WHERE request_id=?''', (request_id,)).fetchone()
        return dict(zip(('request_id', 'origin', 'dst', 'payload_sha256', 'payload_bytes', 'packet_seq',
                         'origin_boot', 'sent_at', 'status', 'error'), row)) if row else None

    def injection_receipt(self, injection):
        """Return a stored matching destination observation without a wall-clock filter."""
        if not injection or type(injection.get('origin_boot')) is not int or type(injection.get('packet_seq')) is not int:
            return None
        with self.lock:
            row=self.db.execute('''SELECT packet_id,origin,origin_boot,seq,dst,kind,payload_bytes,payload_sha256,
                segment,record_at_ms,observed_at,observer_node,gap_before FROM packets
                WHERE origin=? AND origin_boot=? AND seq=? AND dst=? AND payload_sha256=?
                AND observer_node=dst AND kind='destination_received' AND source <> 'pc_injection'
                ORDER BY observed_at DESC LIMIT 1''',
                (injection['origin'],injection['origin_boot'],injection['packet_seq'],injection['dst'],injection['payload_sha256'])).fetchone()
        return self._summary(row) if row else None

    def upload_status(self):
        with self.lock:
            pending, failed, uploaded = self.db.execute('''SELECT
                SUM(uploaded_at IS NULL AND attempts=0),
                SUM(uploaded_at IS NULL AND attempts>0),
                SUM(uploaded_at IS NOT NULL) FROM upload_outbox u JOIN packets p ON p.packet_id=u.packet_id
                WHERE p.source <> 'pc_injection' ''').fetchone()
        return dict(pending=int(pending or 0), failed=int(failed or 0), uploaded=int(uploaded or 0),
                    configured=False, reason='upload endpoint not configured')

    def pending_upload(self, limit=100):
        with self.lock:
            rows = self.db.execute('''SELECT p.packet_id,p.origin,p.origin_boot,p.seq,p.dst,p.kind,p.payload,
                p.payload_sha256,p.payload_bytes,p.segment,p.record_at_ms,p.observed_at,p.observer_node,p.source
                FROM packets p JOIN upload_outbox u ON u.packet_id=p.packet_id
                WHERE u.uploaded_at IS NULL AND u.next_try_at<=? AND p.source <> 'pc_injection' ORDER BY p.observed_at LIMIT ?''',
                (int(time.time() * 1000), int(limit))).fetchall()
        items = []
        for row in rows:
            items.append(dict(packet_id=row[0], origin=row[1], origin_boot=row[2], seq=row[3], dst=row[4],
                              kind=row[5], payload_hex=bytes(row[6]).hex(), payload_sha256=row[7],
                              payload_bytes=row[8], segment=row[9], record_at_ms=row[10], observed_at=row[11],
                              observer_node=row[12], source=row[13]))
        return items

    def mark_uploaded(self, ids):
        with self.lock:
            self.db.executemany('UPDATE upload_outbox SET uploaded_at=?, last_error=NULL WHERE packet_id=?',
                                [(int(time.time() * 1000), value) for value in ids])
            self.db.commit()

    def mark_upload_failed(self, ids, error):
        with self.lock:
            now = int(time.time() * 1000)
            for value in ids:
                row = self.db.execute('SELECT attempts FROM upload_outbox WHERE packet_id=? AND uploaded_at IS NULL', (value,)).fetchone()
                if not row:
                    continue
                delay_ms = min(300000, 5000 * (2 ** min(row[0], 6)))
                self.db.execute('''UPDATE upload_outbox SET attempts=attempts+1,
                    next_try_at=?, last_error=? WHERE packet_id=? AND uploaded_at IS NULL''',
                    (now + delay_ms, str(error)[:400], value))
            self.db.commit()

    def retry_uploads(self):
        """Make failed records eligible now; only an ACK marks them uploaded."""
        with self.lock:
            changed = self.db.execute('''UPDATE upload_outbox SET next_try_at=0
                WHERE uploaded_at IS NULL AND attempts>0''').rowcount
            self.db.commit()
        return changed

    def prune(self):
        cutoff = int(time.time() * 1000) - self.retention_ms
        removed = 0
        with self.lock:
            removed += self.db.execute('''DELETE FROM packets WHERE observed_at<? AND packet_id IN
                (SELECT packet_id FROM upload_outbox WHERE uploaded_at IS NOT NULL)''', (cutoff,)).rowcount
            edge = self.db.execute('SELECT observed_at FROM packets ORDER BY observed_at DESC LIMIT 1 OFFSET ?',
                                   (self.max_rows - 1,)).fetchone()
            if edge:
                # Never discard an unacknowledged outbox entry to satisfy the soft row cap.
                removed += self.db.execute('''DELETE FROM packets WHERE observed_at<? AND packet_id IN
                    (SELECT packet_id FROM upload_outbox WHERE uploaded_at IS NOT NULL)''', (edge[0],)).rowcount
            self.db.commit()
        return removed

    def status(self):
        with self.lock:
            count, oldest, newest, size = self.db.execute(
                'SELECT COUNT(*),MIN(observed_at),MAX(observed_at),SUM(payload_bytes) FROM packets').fetchone()
            by_kind = dict(self.db.execute('SELECT kind,COUNT(*) FROM packets GROUP BY kind').fetchall())
        return dict(packets=int(count or 0), payload_bytes=int(size or 0), oldest_ms=oldest, newest_ms=newest,
                    by_kind=by_kind, seen=self.seen, inserted=self.inserted, duplicates=self.duplicates,
                    gaps=self.gaps, database=str(self.path), upload=self.upload_status())

    def close(self):
        with self.lock:
            self.db.commit()
            self.db.close()
