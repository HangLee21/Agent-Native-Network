"""Two independent one-shot manual sends; no topology or filter writes."""
import concurrent.futures
import hashlib
import json
import re
import sqlite3
import threading
import time
import uuid
from pathlib import Path

MAC = re.compile(r'^[0-9a-f]{2}(?::[0-9a-f]{2}){5}$')

def run(client_factory, db_path, flows):
    """Create a new evidence DB; never resume or repeat a prior run."""
    if len(flows) != 2:
        raise ValueError('exactly two flows required')
    normalized = []
    for f in flows:
        src, dst, payload = f['src'].lower(), f['dst'].lower(), f['payload_hex'].lower()
        if not MAC.fullmatch(src) or not MAC.fullmatch(dst) or not re.fullmatch(r'(?:[0-9a-f]{2}){1,160}', payload):
            raise ValueError('invalid flow')
        normalized.append((src, dst, payload))
    if len({n for src, dst, _ in normalized for n in (src, dst)}) != 4:
        raise ValueError('four distinct nodes required')
    # Exclusive creation prevents both accidental reuse and concurrent runs on this evidence path.
    with open(db_path, 'x', encoding='utf-8'):
        pass
    db = sqlite3.connect(db_path)
    db.execute('CREATE TABLE flows (request_id TEXT PRIMARY KEY, src TEXT, dst TEXT, payload_sha256 TEXT, state TEXT, result TEXT)')
    ids = [uuid.uuid4().hex for _ in normalized]
    for rid, (src, dst, payload) in zip(ids, normalized):
        db.execute('INSERT INTO flows VALUES (?,?,?,?,?,?)', (rid, src, dst, hashlib.sha256(bytes.fromhex(payload)).hexdigest(), 'not_sent', None))
    db.commit()
    boots = {}
    try:
        for mac in sorted({n for src, dst, _ in normalized for n in (src, dst)}):
            info = client_factory().call(mac, 'info', {}, uuid.uuid4().hex, timeout=12)
            caps = info.get('tailnet_control', {})
            if (info.get('ok') is not True or info.get('cmd') != 'info' or str(info.get('node_id', '')).lower() != mac or
                type(info.get('boot_id')) is not int or info['boot_id'] <= 0 or
                info.get('link_filter_enabled') is not False or caps.get('lease_state') != 'none' or
                caps.get('legacy_control_fenced') is True):
                raise RuntimeError('preflight_unavailable_or_busy')
            boots[mac] = info['boot_id']
    except Exception:
        db.execute("UPDATE flows SET state='preflight_failed'")
        db.commit(); db.close()
        raise
    # Commit before dispatch. A crash from this point means unknown, never automatic replay.
    db.execute("UPDATE flows SET state='dispatch_reserved'"); db.commit()
    barrier = threading.Barrier(2, timeout=5)
    def send(index):
        src, dst, payload = normalized[index]
        try:
            client = client_factory()
            barrier.wait()
            start = time.monotonic_ns()
            reply = client.call(src, 'send_manual', {'dst': dst, 'payload_hex': payload}, ids[index], timeout=12)
            end = time.monotonic_ns()
            seq, boot = reply.get('packet_seq'), reply.get('origin_boot')
            if (reply.get('ok') is not True or reply.get('cmd') != 'send' or
                str(reply.get('origin', '')).lower() != src or str(reply.get('dst', '')).lower() != dst or
                type(seq) is not int or not 1 <= seq <= 0xffffffff or boot != boots[src]):
                return {'state': 'unknown', 'reason': 'unverified_send_reply', 'start_ns': start, 'end_ns': end}
            return {'state': 'source_accepted', 'origin_boot': boot, 'seq': seq,
                    'destination_boot_preflight': boots[dst], 'destination_status': 'unconfirmed',
                    'start_ns': start, 'end_ns': end}
        except Exception:
            return {'state': 'unknown', 'reason': 'send_or_dispatch_uncertain'}
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(send, range(2)))
    for rid, result in zip(ids, results):
        db.execute('UPDATE flows SET state=?, result=? WHERE request_id=?', (result['state'], json.dumps(result), rid))
    db.commit(); db.close()
    return [{'request_id': rid, 'src': src, 'dst': dst,
             'payload_sha256': hashlib.sha256(bytes.fromhex(payload)).hexdigest(), **result}
            for rid, (src, dst, payload), result in zip(ids, normalized, results)]

def main():
    import argparse
    parser = argparse.ArgumentParser(description='One-shot dual-source demo. Requires explicit mapping and new evidence DB.')
    parser.add_argument('--mapping', required=True)
    parser.add_argument('--flows', required=True, help='JSON file containing two src/dst/payload_hex objects')
    parser.add_argument('--db', required=True, help='new evidence SQLite path; never reused')
    parser.add_argument('--execute', action='store_true', required=True)
    args = parser.parse_args()
    from .tailnet_frozen import TailnetClient
    flows = json.loads(Path(args.flows).read_text(encoding='utf-8-sig'))
    print(json.dumps(run(lambda: TailnetClient(args.mapping), args.db, flows), ensure_ascii=False))

if __name__ == '__main__':
    main()
