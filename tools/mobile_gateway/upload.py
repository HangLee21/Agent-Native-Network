"""Optional bounded HTTP uploader for the durable packet outbox."""
import http.client
import argparse
import ipaddress
import json
import os
from pathlib import Path
import sqlite3
import threading
import time
from urllib.parse import urlsplit

INGEST_PATH = '/api/v1/network/ingest/batches'
MAX_RESPONSE = 65536


def _configuration(env):
    url = env.get('NETWORK_UPLOAD_URL', '').strip()
    token = env.get('NETWORK_UPLOAD_TOKEN', '').strip()
    site = env.get('NETWORK_UPLOAD_SITE_ID', '').strip()
    if not url and not token and not site:
        return None, 'upload endpoint not configured'
    if not url or not token or not site:
        return None, 'NETWORK_UPLOAD_URL, NETWORK_UPLOAD_TOKEN and NETWORK_UPLOAD_SITE_ID are required'
    if len(token) > 4096 or any(ord(ch) < 33 or ord(ch) > 126 for ch in token) or len(site) > 128:
        return None, 'invalid upload token or site id'
    try:
        parsed = urlsplit(url)
        port = parsed.port
        if (parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or
                parsed.password or parsed.path != INGEST_PATH or parsed.query or parsed.fragment):
            raise ValueError()
        host = parsed.hostname
        if parsed.scheme == 'http':
            try:
                local = ipaddress.ip_address(host).is_loopback
            except ValueError:
                local = host.lower() == 'localhost'
            if not local:
                raise ValueError()
    except ValueError:
        return None, 'invalid upload URL: use HTTPS, or HTTP only for loopback, with the ingest path'
    return (parsed.scheme, host, port, token, site), None


class PacketUploader:
    """Single worker; only a complete, matching response commits an outbox batch."""
    def __init__(self, store, env=None, poll_seconds=1, *, autostart=True):
        self.store = store
        self.config, self.reason = _configuration(os.environ if env is None else env)
        self.poll_seconds = poll_seconds
        self.stop_event = threading.Event()
        self.wake = threading.Event()
        self.lock = threading.Lock()
        self.last_error = None
        self.last_success_ms = None
        self.worker = None
        if self.config and autostart:
            self.worker = threading.Thread(target=self._run, name='packet-outbox-uploader', daemon=True)
            self.worker.start()

    def status(self):
        value = self.store.upload_status()
        with self.lock:
            value.update(configured=bool(self.config), reason=self.reason,
                         worker_running=bool(self.worker and self.worker.is_alive()),
                         last_error=self.last_error, last_success_ms=self.last_success_ms)
        return value

    def retry(self):
        if not self.config:
            return False, self.reason
        count = self.store.retry_uploads()
        self.wake.set()
        return True, count

    def close(self):
        self.stop_event.set()
        self.wake.set()
        if self.worker:
            self.worker.join()  # network requests have bounded time and response sizes

    def _run(self):
        while not self.stop_event.is_set():
            try:
                if self.run_once() != 'idle':
                    continue
            except Exception:
                with self.lock: self.last_error = 'outbox worker error'
            self.wake.wait(self.poll_seconds)
            self.wake.clear()

    def run_once(self):
        if not self.config:
            raise ValueError(self.reason)
        batch = self.store.pending_upload(limit=100)
        if not batch:
            return 'idle'
        ids = [p['packet_id'] for p in batch]
        try:
            self._send(batch)
        except (OSError, ValueError, TypeError, http.client.HTTPException) as exc:
            # Avoid recording response bodies, URLs, or authorization secrets.
            category = str(exc) if isinstance(exc, ValueError) else 'upload request failed'
            self.store.mark_upload_failed(ids, category)
            with self.lock: self.last_error = category
            return 'failed'
        self.store.mark_uploaded(ids)
        with self.lock:
            self.last_error = None
            self.last_success_ms = int(time.time() * 1000)
        return 'uploaded'

    def _send(self, batch):
        scheme, host, port, token, site = self.config
        body = json.dumps({'schema': 'network.packets.v1', 'site_id': site, 'packets': batch},
                          ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        connection = (http.client.HTTPSConnection if scheme == 'https' else http.client.HTTPConnection)(host, port, timeout=3)
        try:
            connection.request('POST', INGEST_PATH, body=body,
                               headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json',
                                        'Accept': 'application/json', 'Connection': 'close'})
            response = connection.getresponse()
            if response.status != 200:
                raise ValueError('upload HTTP status %d' % response.status)
            deadline = time.monotonic() + 5
            parts, size = [], 0
            while True:
                if time.monotonic() >= deadline:
                    raise ValueError('upload response deadline exceeded')
                part = response.read1(min(4096, MAX_RESPONSE + 1 - size))
                if not part:
                    break
                parts.append(part)
                size += len(part)
                if size > MAX_RESPONSE:
                    raise ValueError('upload response too large')
            try:
                ack = json.loads(b''.join(parts).decode('utf-8'))
            except (ValueError, UnicodeError):
                raise ValueError('invalid upload acknowledgement') from None
            ids = [p['packet_id'] for p in batch]
            if (not isinstance(ack, dict) or ack.get('schema') != 'network.packets.ack.v1' or
                    ack.get('site_id') != site or not isinstance(ack.get('packet_ids'), list) or
                    any(not isinstance(i, str) for i in ack['packet_ids']) or
                    len(ack['packet_ids']) != len(ids) or set(ack['packet_ids']) != set(ids)):
                raise ValueError('upload acknowledgement does not match complete batch')
        finally:
            connection.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description='Upload at most one eligible local outbox batch.')
    parser.add_argument('--db', required=True, type=Path, help='existing capture SQLite database')
    parser.add_argument('--once', action='store_true', required=True)
    args = parser.parse_args(argv)
    config, reason = _configuration(os.environ)
    if not config:
        parser.exit(2, reason + '\n')
    try:
        # Open read-only first: never initialize an arbitrary or missing database.
        uri = args.db.resolve().as_uri() + '?mode=ro'
        with sqlite3.connect(uri, uri=True) as db:
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not {'packets', 'upload_outbox'}.issubset(tables):
                raise ValueError('database is not an existing packet outbox')
            packet_cols = {r[1] for r in db.execute('PRAGMA table_info(packets)')}
            outbox_cols = {r[1] for r in db.execute('PRAGMA table_info(upload_outbox)')}
            if not ({'packet_id', 'origin', 'origin_boot', 'seq', 'dst', 'kind', 'payload',
                     'payload_sha256', 'payload_bytes', 'segment', 'record_at_ms', 'observed_at',
                     'observer_node', 'native_cursor', 'source', 'gap_before'} <= packet_cols and
                    {'packet_id', 'attempts', 'next_try_at', 'uploaded_at', 'last_error'} <= outbox_cols):
                raise ValueError('database is not an existing packet outbox')
        from .packets import PacketStore
        store = PacketStore(args.db, require_existing=True)
        try:
            uploader = PacketUploader(store, autostart=False)
            result = uploader.run_once()
            print(json.dumps({'result': result, 'upload': uploader.status()}, ensure_ascii=False))
            return 1 if result == 'failed' else 0
        finally:
            store.close()
    except (OSError, sqlite3.Error, ValueError) as exc:
        parser.exit(2, 'outbox unavailable: %s\n' % type(exc).__name__)


if __name__ == '__main__':
    raise SystemExit(main())
