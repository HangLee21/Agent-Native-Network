"""Bounded actual-board records; cache reads never acquire UART/controller locks."""
import json
import os
import re
import queue
import sqlite3
import threading
import time
import urllib.request
from urllib.parse import quote

CAPACITY = 512
MAX_CURSOR = 9007199254740991
STALE_AFTER_MS = 30000
MAC = re.compile(r'^[0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5}$')
REQUEST_ID = re.compile(r'^[A-Za-z0-9_-]{8,96}$')


def error(code):
    return {'ok': False, 'reply': None, 'error': code}


class DisabledCache:
    def accept(self, command, reply):
        pass


def open_record_cache(path):
    try:
        return RecordCache(path)
    except (sqlite3.Error, OSError):
        return DisabledCache()


class AsyncUploader:
    """Preserve best-effort HTTP push without blocking the UART owner."""
    def __init__(self):
        self.pending = queue.Queue(maxsize=16)
        self.dropped = self.failed = 0
        threading.Thread(target=self._run, daemon=True, name='reader-record-push').start()

    def submit(self, request):
        try:
            self.pending.put_nowait(request)
        except queue.Full:
            self.dropped += 1

    def _run(self):
        while True:
            request = self.pending.get()
            try:
                with urllib.request.urlopen(request, timeout=5) as response:
                    response.read(65536)
            except (OSError, ValueError):
                self.failed += 1
            finally:
                self.pending.task_done()


class RecordCache:
    def __init__(self, path):
        self.db = sqlite3.connect(path, timeout=0.1)
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('CREATE TABLE IF NOT EXISTS meta (id INTEGER PRIMARY KEY CHECK(id=1), observer TEXT, boot INTEGER, updated REAL, gap INTEGER)')
        self.db.execute('CREATE TABLE IF NOT EXISTS records (observer TEXT, boot INTEGER, cursor INTEGER, row TEXT NOT NULL, PRIMARY KEY(observer,boot,cursor))')
        self.db.commit()
        self.identity = None

    def accept(self, command, reply):
        if not isinstance(reply, dict) or reply.get('ok') is not True or reply.get('cmd') != command.get('cmd'):
            return
        mac, boot = reply.get('node_id'), reply.get('boot_id')
        if not isinstance(mac, str) or not MAC.fullmatch(mac) or type(boot) is not int or not 1 <= boot <= 0xffffffff:
            return
        mac = mac.lower()
        if command['cmd'] == 'info':
            self.identity = (mac, boot)
            try:
                with self.db:
                    meta = self.db.execute('SELECT observer,boot FROM meta WHERE id=1').fetchone()
                    if meta and meta != (mac, boot):
                        self.db.execute('DELETE FROM records')
                        self.db.execute('DELETE FROM meta')
            except sqlite3.Error:
                self.identity = None
            return
        if command['cmd'] != 'field_records' or self.identity != (mac, boot):
            return
        rows, after_in, after_out = reply.get('records'), command.get('after', 0), reply.get('after')
        if not isinstance(rows, list) or len(rows) > 8 or type(after_in) is not int or type(after_out) is not int or not 0 <= after_in <= after_out <= MAX_CURSOR or type(reply.get('truncated')) is not bool:
            raise ValueError('invalid records page')
        previous = after_in
        for row in rows:
            if not isinstance(row, dict) or type(row.get('cursor')) is not int or not previous < row['cursor'] <= after_out or len(json.dumps(row, ensure_ascii=True).encode()) > 1400:
                raise ValueError('invalid record')
            previous = row['cursor']
        if previous != after_out:
            raise ValueError('invalid after cursor')
        try:
            with self.db:
                meta = self.db.execute('SELECT observer,boot,gap FROM meta WHERE id=1').fetchone()
                if not meta or meta[:2] != (mac, boot):
                    self.db.execute('DELETE FROM records')
                    self.db.execute('INSERT OR REPLACE INTO meta VALUES(1,?,?,?,?)', (mac, boot, time.time(), 1 if after_in or reply['truncated'] else 0))
                    gap = bool(after_in or reply['truncated'])
                else:
                    gap = bool(meta[2] or reply['truncated'])
                last = self.db.execute('SELECT MAX(cursor) FROM records WHERE observer=? AND boot=?', (mac, boot)).fetchone()[0]
                if (last is None and after_in > 0) or (last is not None and after_in > last):
                    gap = True
                if rows and ((last is None and rows[0]['cursor'] != 1) or (last is not None and rows[0]['cursor'] > last + 1)):
                    gap = True
                if any(rows[i]['cursor'] != rows[i - 1]['cursor'] + 1 for i in range(1, len(rows))):
                    gap = True
                for row in rows:
                    data = json.dumps(row, sort_keys=True, separators=(',', ':'))
                    existing = self.db.execute('SELECT row FROM records WHERE observer=? AND boot=? AND cursor=?', (mac, boot, row['cursor'])).fetchone()
                    if existing and existing[0] != data:
                        gap = True
                    else:
                        self.db.execute('INSERT OR IGNORE INTO records VALUES(?,?,?,?)', (mac, boot, row['cursor'], data))
                self.db.execute('DELETE FROM records WHERE rowid IN (SELECT rowid FROM records ORDER BY cursor DESC LIMIT -1 OFFSET ?)', (CAPACITY,))
                self.db.execute('UPDATE meta SET updated=?,gap=? WHERE id=1', (time.time(), int(gap)))
        except sqlite3.Error:
            # The UART wrapper catches this and emits reader_cache_error.
            raise


def read_cache(path, request):
    if not isinstance(request, dict) or set(request) != {'request_id', 'expected_mac', 'cmd', 'args'} or request.get('cmd') not in ('cached_records', 'cached_find'):
        return error('invalid_cache_request')
    mac, args, rid = request.get('expected_mac'), request.get('args'), request.get('request_id')
    cmd = request['cmd']
    fields = {'boot_id', 'after', 'limit'} if cmd == 'cached_records' else {'boot_id', 'origin', 'origin_boot', 'seq', 'dst', 'payload_hex'}
    if not isinstance(rid, str) or not REQUEST_ID.fullmatch(rid) or not isinstance(mac, str) or not MAC.fullmatch(mac) or not isinstance(args, dict) or set(args) != fields:
        return error('invalid_cache_request')
    boot = args['boot_id']
    after, limit = (args['after'], args['limit']) if cmd == 'cached_records' else (0, 8)
    if type(boot) is not int or not 1 <= boot <= 0xffffffff or type(after) is not int or not 0 <= after <= MAX_CURSOR or type(limit) is not int or not 1 <= limit <= 8:
        return error('invalid_cache_request')
    if cmd == 'cached_find':
        origin, dst, origin_boot, seq, payload = (args[x] for x in ('origin', 'dst', 'origin_boot', 'seq', 'payload_hex'))
        if (not isinstance(origin, str) or not MAC.fullmatch(origin) or not isinstance(dst, str) or not MAC.fullmatch(dst)
                or type(origin_boot) is not int or not 1 <= origin_boot <= 0xffffffff
                or type(seq) is not int or not 1 <= seq <= 0xffffffff
                or not isinstance(payload, str) or len(payload) > 320 or len(payload) % 2
                or not re.fullmatch(r'[0-9a-fA-F]*', payload)):
            return error('invalid_cache_request')
    try:
        uri = 'file:' + quote(os.path.abspath(path).replace('\\', '/'), safe='/:') + '?mode=ro'
        db = sqlite3.connect(uri, uri=True, timeout=0.1)
        try:
            db.execute('BEGIN')
            meta = db.execute('SELECT observer,boot,updated,gap FROM meta WHERE id=1').fetchone()
            if not meta or meta[:2] != (mac.lower(), boot):
                return error('cache_identity_or_boot_unavailable')
            low, high = db.execute('SELECT MIN(cursor),MAX(cursor) FROM records WHERE observer=? AND boot=?', (mac.lower(), boot)).fetchone()
            if cmd == 'cached_records':
                rows = db.execute('SELECT row FROM records WHERE observer=? AND boot=? AND cursor>? ORDER BY cursor LIMIT ?', (mac.lower(), boot, after, limit)).fetchall()
                records = [json.loads(row[0]) for row in rows]
            else:
                rows = db.execute('SELECT row FROM records WHERE observer=? AND boot=? ORDER BY cursor LIMIT ?', (mac.lower(), boot, CAPACITY)).fetchall()
                records = []
                for (row,) in rows:
                    item = json.loads(row)
                    if (isinstance(item, dict) and isinstance(item.get('origin'), str) and item['origin'].lower() == origin.lower()
                            and type(item.get('origin_boot')) is int and item['origin_boot'] == origin_boot
                            and type(item.get('seq')) is int and item['seq'] == seq
                            and isinstance(item.get('dst'), str) and item['dst'].lower() == dst.lower()
                            and isinstance(item.get('payload_hex'), str) and item['payload_hex'].lower() == payload.lower()):
                        records.append(item)
                match_count = len(records)
                records = records[:8]
            age_ms = int((time.time() - meta[2]) * 1000)
            reply = {'ok': True, 'cmd': cmd, 'node_id': mac.lower(),
                     'observer': mac.lower(), 'boot_id': boot, 'records': records,
                     'after': records[-1]['cursor'] if records else after,
                     'oldest_cursor': low, 'latest_cursor': high,
                     'gap': bool(meta[3] or (low is not None and after < low - 1)),
                     'updated_at_ms': int(meta[2] * 1000), 'age_ms': age_ms if age_ms >= 0 else None,
                     'source': 'reader_cache', 'capacity': CAPACITY}
            if cmd == 'cached_find':
                capture_gap_unknown = bool(meta[3])
                history_before_window_unavailable = low is not None and low > 1
                scope = ('capture_gap_unknown' if capture_gap_unknown else
                         'history_before_window_unavailable' if history_before_window_unavailable else
                         'no_known_cache_gap')
                reply.update(match_count=match_count, matches_truncated=match_count > len(records),
                             stale=None if age_ms < 0 else age_ms > STALE_AFTER_MS,
                             stale_after_ms=STALE_AFTER_MS, gap_detail_version=1,
                             capture_gap_unknown=capture_gap_unknown,
                             history_before_window_unavailable=history_before_window_unavailable,
                             gap_scope=scope)
            return {'ok': True, 'reply': reply, 'error': None}
        finally:
            db.close()
    except (sqlite3.Error, OSError, ValueError):
        return error('cache_unavailable')
