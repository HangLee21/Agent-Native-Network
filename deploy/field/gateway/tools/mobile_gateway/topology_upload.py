"""Opt-in, bounded uploader of the selected local LoRa topology snapshot."""
import argparse
import hashlib
import http.client
import ipaddress
import json
import os
import sqlite3
import threading
import time
import uuid
from urllib.parse import urlsplit

from .upload import _environment_configuration

SESSION = '/api/v1/network/ingest/topology/session'
INGEST = '/api/v1/network/ingest/topology'
MAX_BYTES = 262144
MAX_SAFE = 9007199254740991

RECEIVER = 'gateway_id state gateway_observed gateway_last_seen_age_ms gateway_last_pull_age_ms gateway_status_age_ms last_rx_age_ms recent_threshold_ms channel frequency_hz frames lrn1_frames foreign_frames bad_frames worker_state local_receiver_unreachable mode'.split()
REPORT = 'frame_schema observer_id node_number observer_boot report_seq snapshot_at_ms wifi_group total_rows report_period_ms tx_delay_ms truncated'.split()
NEIGHBOR = 'peer_id peer_boot state valid valid_flags seen_age_ms ack_age_ms wifi_rssi_dbm rssi_dbm rf_age_ms wifi_channel channel link_source'.split()
STATUS = 'reset_reason supply_mv die_temp_c heap_free_kb queue_depth tx_drops routes lora_tx_power_dbm lora_sf fault_flags pi_flags pi_cpu_temp_c pi_load_x10 pi_mem_free_mb pi_wifi_rssi serial_errors battery_pct wifi_channel'.split()
GPS = 'flags valid fix_3d lat_e7 lon_e7 alt_m speed_cms heading_cdeg sats hdop_x10 vdop_x10'.split()
LORA = 'rssi_dbm rssi snr_db lsnr frequency_hz freq channel chan datarate coding_rate rf_chain'.split()
QUALITY = 'samples sequence_span observed_fraction last_interval_ms max_interval_ms'.split()


def fields(value, names):
    if not isinstance(value, dict):
        return {}
    return {key: value[key] for key in names if key in value and (value[key] is None or type(value[key]) in (str, int, float, bool))}


def clean_snapshot(value):
    """Export only observation fields; no endpoints, payloads or configuration."""
    pending = [value]
    while pending:
        current = pending.pop()
        if isinstance(current, dict):
            if any(current.get(k) is True for k in ('synthetic', 'mock', 'fake_gps')) or any(isinstance(current.get(k), str) and current[k].lower().startswith(('synthetic', 'mock', 'demo', 'simulation', 'replay')) for k in ('source', 'provenance', 'mode', 'view_mode')):
                raise ValueError('synthetic source')
            pending.extend(current.values())
        elif isinstance(current, list):
            pending.extend(current)
    if not isinstance(value, dict) or value.get('schema') != 'lora.topology.v1' or value.get('source') not in ('gateway_udp_lrn1', 'lora_received_snapshot'):
        raise ValueError('source unavailable or unsupported')
    receiver = value.get('receiver')
    if not isinstance(receiver, dict) or receiver.get('gateway_observed') is not True or receiver.get('state') == 'unavailable':
        raise ValueError('source unavailable')
    if 'source_id' in value and not value['source_id']:
        raise ValueError('no selected source')
    rows = value.get('reports')
    if not isinstance(rows, list) or len(rows) > 128:
        raise ValueError('invalid reports')
    result = {'schema': 'lora.topology.v1', 'source': value['source'], 'receiver': fields(receiver, RECEIVER), 'reports': [], 'labels': {}}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get('report'), dict):
            raise ValueError('invalid report')
        report = fields(row['report'], REPORT)
        neighbors = row['report'].get('neighbors')
        if report.get('frame_schema') != 'LRN1' or not isinstance(neighbors, list) or len(neighbors) > 128:
            raise ValueError('invalid LRN1 report')
        report['neighbors'] = [fields(n, NEIGHBOR) for n in neighbors if isinstance(n, dict)]
        item = fields(row, 'gateway_id gateway_boot pc_receive_age_ms status_age_ms gps_age_ms recent_threshold_ms node_observation_state'.split())
        item['report'] = report
        for key, allowed in (('status', STATUS), ('gps', GPS), ('lora', LORA), ('uplink_quality', QUALITY)):
            block = row.get(key, row['report'].get(key))
            item[key] = fields(block, allowed) if isinstance(block, dict) else None
        result['reports'].append(item)
    # Only labels keyed by observed identifiers, and only plain string values.
    labels = value.get('labels')
    ids = {r['report'].get('observer_id') for r in result['reports']}
    for r in result['reports']:
        ids.update(n.get('peer_id') for n in r['report']['neighbors'])
    if isinstance(labels, dict):
        result['labels'] = {k: v for k, v in labels.items() if k in ids and isinstance(v, str) and len(v) <= 128}
    for key in ('selection_epoch',):
        if key in value and (value[key] is None or type(value[key]) in (str, int)):
            result[key] = value[key]
    return result


def local_source(url):
    p = urlsplit(url)
    try:
        is_local = ipaddress.ip_address(p.hostname).is_loopback
    except (ValueError, TypeError):
        is_local = p.hostname == 'localhost'
    if p.scheme != 'http' or not is_local or p.username or p.password or p.query or p.fragment or p.path != '/api/v1/lora/topology':
        raise ValueError('source must be the loopback topology endpoint')
    return p.hostname, p.port


def request_json(scheme, host, port, method, path, body=None, token=None):
    conn = (http.client.HTTPSConnection if scheme == 'https' else http.client.HTTPConnection)(host, port, timeout=4)
    headers = {'Accept': 'application/json', 'Connection': 'close'}
    if token:
        headers['Authorization'] = 'Bearer ' + token
    if body is not None:
        body = json.dumps(body, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')
        headers['Content-Type'] = 'application/json'
    try:
        conn.request(method, path, body=body, headers=headers)
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError('HTTP status %d' % response.status)
        raw = response.read(MAX_BYTES * 2 + 1)
        if len(raw) > MAX_BYTES * 2:
            raise ValueError('response too large')
        value = json.loads(raw.decode('utf-8'))
        if not isinstance(value, dict):
            raise ValueError('invalid response')
        return value
    finally:
        conn.close()


class TopologyUploader:
    def __init__(self, state_path, source_url, config=None):
        self.config, reason = _environment_configuration() if config is None else (config, None)
        if not self.config:
            raise ValueError(reason)
        self.source_host, self.source_port = local_source(source_url)
        self.db = sqlite3.connect(str(state_path), timeout=5)
        self.db.execute('PRAGMA synchronous=FULL')
        self.db.execute('CREATE TABLE IF NOT EXISTS topology_publisher (site TEXT PRIMARY KEY, publisher TEXT NOT NULL, registration TEXT NOT NULL, expected INTEGER NOT NULL, epoch INTEGER, seq INTEGER NOT NULL)')
        columns = {row[1] for row in self.db.execute('PRAGMA table_info(topology_publisher)')}
        if 'last_capture_ms' not in columns:
            self.db.execute('ALTER TABLE topology_publisher ADD COLUMN last_capture_ms INTEGER')
        site = self.config[4]
        with self.db:
            self.db.execute('INSERT OR IGNORE INTO topology_publisher (site, publisher, registration, expected, epoch, seq) VALUES (?, ?, ?, 0, NULL, 0)', (site, uuid.uuid4().hex, uuid.uuid4().hex))

    def close(self):
        self.db.close()

    def _post(self, path, body):
        scheme, host, port, token, _ = self.config
        return request_json(scheme, host, port, 'POST', path, body, token)

    def prepare_new_session(self):
        """Explicit operator recovery only; persist registration before any HTTP."""
        site = self.config[4]
        with self.db:
            row = self.db.execute('SELECT epoch, expected FROM topology_publisher WHERE site=?', (site,)).fetchone()
            epoch, expected = row
            if epoch is None:
                if expected > 0:
                    return  # a previous recovery attempt may have an unknown ACK
                raise ValueError('no registered session to replace')
            if epoch >= MAX_SAFE:
                raise ValueError('publisher epoch exhausted')
            self.db.execute('UPDATE topology_publisher SET registration=?, expected=?, epoch=NULL, seq=0, last_capture_ms=NULL WHERE site=? AND epoch=?',
                            (uuid.uuid4().hex, epoch, site, epoch))

    def run_once(self):
        clocked = 'ANN_CLOCK_DIR' in os.environ
        if clocked:
            import ann_clock
            root, key = ann_clock.clock_dir(), ann_clock.boot_id()
            ann_clock.live_ms(root, key, ann_clock.boot_us())
        site = self.config[4]
        publisher, registration, expected, epoch, _ = self.db.execute('SELECT publisher, registration, expected, epoch, seq FROM topology_publisher WHERE site=?', (site,)).fetchone()
        if epoch is None:
            registration_body = dict(schema='network.topology.session.v1', site_id=site, publisher_id=publisher, registration_id=registration, expected_epoch=expected)
            ack = self._post(SESSION, registration_body)
            if any(ack.get(k) != v for k, v in dict(schema='network.topology.session.ack.v1', site_id=site, publisher_id=publisher, registration_id=registration).items()) or type(ack.get('publisher_epoch')) is not int or ack['publisher_epoch'] != expected + 1:
                raise ValueError('session acknowledgement mismatch')
            epoch = ack['publisher_epoch']
            with self.db:
                self.db.execute('UPDATE topology_publisher SET epoch=? WHERE site=? AND epoch IS NULL', (epoch, site))
        raw = request_json('http', self.source_host, self.source_port, 'GET', '/api/v1/lora/topology')
        captured = (ann_clock.live_ms(root, key, ann_clock.boot_us())
                    if clocked else int(time.time() * 1000))
        snapshot = json.dumps(clean_snapshot(raw), ensure_ascii=False, separators=(',', ':'), allow_nan=False)
        data = snapshot.encode('utf-8')
        if len(data) > MAX_BYTES:
            raise ValueError('snapshot too large')
        digest = hashlib.sha256(data).hexdigest()
        with self.db:
            changed = self.db.execute('UPDATE topology_publisher SET seq=seq+1, last_capture_ms=? WHERE site=? AND epoch=? AND seq<? AND (last_capture_ms IS NULL OR last_capture_ms<=?)', (captured, site, epoch, MAX_SAFE, captured))
            if changed.rowcount != 1:
                row = self.db.execute('SELECT epoch, seq, last_capture_ms FROM topology_publisher WHERE site=?', (site,)).fetchone()
                if row and row[2] is not None and captured < row[2]:
                    raise ValueError('capture clock regressed')
                raise ValueError('publisher state changed or sequence exhausted')
            seq = self.db.execute('SELECT seq FROM topology_publisher WHERE site=?', (site,)).fetchone()[0]
        body = dict(schema='network.topology.upload.v1', site_id=site, publisher_id=publisher, publisher_epoch=epoch, snapshot_seq=seq, captured_at_ms=captured, snapshot_sha256=digest, topology_json=snapshot)
        ack = self._post(INGEST, body)
        match = dict(schema='network.topology.ack.v1', site_id=site, publisher_id=publisher, publisher_epoch=epoch, snapshot_seq=seq, snapshot_sha256=digest)
        if any(ack.get(k) != v for k, v in match.items()) or type(ack.get('server_received_at_ms')) is not int:
            raise ValueError('snapshot acknowledgement mismatch')
        return {'snapshot_seq': seq, 'server_received_at_ms': ack['server_received_at_ms']}


def main(argv=None):
    parser = argparse.ArgumentParser(description='Opt-in upload of selected local LoRa topology.')
    parser.add_argument('--source', default='http://127.0.0.1:8794/api/v1/lora/topology')
    parser.add_argument('--state', required=True, help='private persistent publisher SQLite path')
    parser.add_argument('--interval', type=float, default=10)
    parser.add_argument('--once', action='store_true')
    parser.add_argument('--demo-http', action='store_true', help='explicitly permit unauthenticated remote HTTP demo')
    parser.add_argument('--new-session', action='store_true', help='after stopping other instances, explicitly CAS-register a replacement epoch')
    args = parser.parse_args(argv)
    if not 2 <= args.interval <= 300:
        parser.error('interval must be 2 to 300 seconds')
    try:
        config, reason = _environment_configuration(allow_demo_http=args.demo_http)
        if not config:
            raise ValueError(reason)
        uploader = TopologyUploader(args.state, args.source, config=config)
    except (ValueError, OSError, sqlite3.Error) as exc:
        parser.exit(2, 'topology uploader unavailable: %s\n' % type(exc).__name__)
    stop = threading.Event()
    try:
        if args.new_session:
            try:
                uploader.prepare_new_session()
            except (ValueError, sqlite3.Error):
                print(json.dumps({'result': 'unavailable', 'reason': 'cannot prepare new session; retain state and request operator review'}), flush=True)
                return 1
        while True:
            try:
                result = uploader.run_once()
                print(json.dumps({'result': 'uploaded', **result}), flush=True)
                failed = False
            except (ValueError, OSError, sqlite3.Error, http.client.HTTPException) as exc:
                safe_reasons = {'HTTP status 409': 'server rejected publisher, sequence or capture time; stop other instances, check clocks and retained state',
                                'waiting for trusted gateway time': 'waiting for gateway time sync, retrying automatically',
                                'capture clock regressed': 'local clock moved backwards; correct clock or explicitly start a new session after stopping other instances',
                                'source unavailable': 'local topology source unavailable',
                                'source unavailable or unsupported': 'local topology source unsupported',
                                'no selected source': 'no selected local source',
                                'snapshot acknowledgement mismatch': 'upload acknowledgement mismatch',
                                'session acknowledgement mismatch': 'session acknowledgement mismatch'}
                print(json.dumps({'result': 'unavailable', 'reason': safe_reasons.get(str(exc), 'source, session or upload failed')}), flush=True)
                failed = True
            if args.once:
                return 1 if failed else 0
            stop.wait(args.interval)
    except KeyboardInterrupt:
        return 0
    finally:
        uploader.close()


if __name__ == '__main__':
    raise SystemExit(main())
