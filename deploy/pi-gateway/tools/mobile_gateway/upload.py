"""Optional bounded HTTP uploader for the durable packet outbox."""
import http.client
import argparse
import ipaddress
import json
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from urllib.parse import urlsplit

INGEST_PATH = '/api/v1/network/ingest/batches'
MAX_RESPONSE = 65536
PROJECT_ROOT = Path(__file__).resolve().parents[2]
UPLOAD_KEYS = frozenset(('NETWORK_SERVER_URL', 'NETWORK_SITE_ID', 'NETWORK_TOKEN',
                         'NETWORK_UPLOAD_URL', 'NETWORK_UPLOAD_SITE_ID', 'NETWORK_UPLOAD_TOKEN'))


def _dotenv_value(raw):
    raw = raw.strip()
    if not raw:
        return ''
    if raw[0] not in ('"', "'"):
        return re.split(r'\s+#', raw, maxsplit=1)[0].strip()
    quote = raw[0]
    chars = []
    i = 1
    while i < len(raw):
        ch = raw[i]
        if ch == quote:
            tail = raw[i + 1:].strip()
            if tail and not tail.startswith('#'):
                raise ValueError('invalid quoted value')
            return ''.join(chars)
        if quote == '"' and ch == '\\' and i + 1 < len(raw) and raw[i + 1] in ('"', '\\'):
            i += 1
            ch = raw[i]
        chars.append(ch)
        i += 1
    raise ValueError('unterminated quoted value')


def _load_dotenv(path=None):
    """Read only uploader keys; no process environment mutation or DB_* parsing."""
    path = path if path is not None else PROJECT_ROOT / '.env'
    try:
        with path.open('r', encoding='utf-8-sig') as stream:
            text = stream.read(65537)
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeError):
        raise ValueError('upload configuration file unavailable') from None
    if len(text) > 65536:
        raise ValueError('upload configuration file too large')
    values = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith('#'):
            continue
        match = re.match(r'^(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*(?:=\s*(.*))?$', stripped)
        if not match or match.group(1) not in UPLOAD_KEYS:
            continue
        key, raw = match.group(1), match.group(2)
        if key in values or raw is None:
            values[key] = None
            continue
        try:
            values[key] = _dotenv_value(raw)
            # Only an unquoted empty value selects demo mode; a nonempty
            # spelling that decodes to empty is ambiguous across runtimes.
            if key == 'NETWORK_TOKEN' and raw.strip() and not values[key]:
                values[key] = None
        except ValueError:
            values[key] = None
    return values


def _configuration(env, file_values=None, allow_demo_http=False):
    file_values = file_values or {}
    def choose(modern, legacy):
        for source, key, from_file in ((env, modern, False), (env, legacy, False),
                                       (file_values, modern, True), (file_values, legacy, True)):
            if key in source:
                return source[key], key, from_file
        return '', modern, False
    url, url_key, _ = choose('NETWORK_SERVER_URL', 'NETWORK_UPLOAD_URL')
    token, token_key, token_from_file = choose('NETWORK_TOKEN', 'NETWORK_UPLOAD_TOKEN')
    site, _, _ = choose('NETWORK_SITE_ID', 'NETWORK_UPLOAD_SITE_ID')
    if any(v is None for v in (url, token, site)):
        return None, 'invalid upload configuration file'
    if token and not token.strip():
        return None, 'invalid upload token'
    if token_from_file and token_key == 'NETWORK_TOKEN' and token and not re.fullmatch(r'[A-Za-z0-9_-]+', token):
        return None, 'invalid .env NETWORK_TOKEN: use letters, digits, underscore or hyphen'
    url, token, site = url.strip(), token.strip(), site.strip()
    if not url and not token and not site:
        return None, 'upload endpoint not configured'
    if not url or not site:
        return None, 'NETWORK_SERVER_URL and NETWORK_SITE_ID are required'
    if (len(token) > 4096 or any(ord(ch) < 33 or ord(ch) > 126 for ch in token) or
            len(site) > 128 or any(ord(ch) < 32 or ord(ch) == 127 for ch in site + url)):
        return None, 'invalid upload token or site id'
    try:
        parsed = urlsplit(url)
        port = parsed.port
        allowed_paths = ('', '/', INGEST_PATH) if url_key == 'NETWORK_SERVER_URL' else (INGEST_PATH,)
        if (parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username is not None or
                parsed.password is not None or parsed.path not in allowed_paths or parsed.query or parsed.fragment):
            raise ValueError()
        host = parsed.hostname
        if parsed.scheme == 'http':
            try:
                local = ipaddress.ip_address(host).is_loopback
            except ValueError:
                local = host.lower() == 'localhost'
            if not local and allow_demo_http is not True:
                raise ValueError()
    except ValueError:
        return None, 'invalid upload URL: use HTTPS, or HTTP only for loopback, with the ingest path'
    return (parsed.scheme, host, port, token, site), None


def _environment_configuration(allow_demo_http=False):
    try:
        values = _load_dotenv()
    except ValueError:
        # Fully supplied process environment remains usable even if .env is unreadable.
        values = {key: None for key in UPLOAD_KEYS}
    return _configuration(os.environ, values, allow_demo_http=allow_demo_http)


class PacketUploader:
    """Single worker; only a complete, matching response commits an outbox batch."""
    def __init__(self, store, env=None, poll_seconds=1, *, autostart=True):
        self.store = store
        self.config, self.reason = _environment_configuration() if env is None else _configuration(env)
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
            headers = {'Content-Type': 'application/json', 'Accept': 'application/json', 'Connection': 'close'}
            if token:
                headers['Authorization'] = 'Bearer ' + token
            connection.request('POST', INGEST_PATH, body=body, headers=headers)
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
    config, reason = _environment_configuration()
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
