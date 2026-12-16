#!/usr/bin/env python3
"""Local bounded topology observation log; never sends control commands."""
import argparse
import datetime
import json
import os
from pathlib import Path
import signal
import time
import urllib.request
import ann_clock

STOP = False
def stop(*_):
    global STOP
    STOP = True

def record(root, url, limit, interval):
    root = Path(root)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    clock = ann_clock.clock_dir()
    if clock is not None:
        key = ann_clock.boot_id()
        session = os.urandom(6).hex()
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    while not STOP:
        begin = time.monotonic()
        if clock is not None:
            tick = ann_clock.boot_us()
        now = datetime.datetime.now(datetime.timezone.utc)
        item = {'schema': 'eora.observation.v1', 'observed_at': now.isoformat(),
                'monotonic_s': begin, 'source': 'gateway_topology'}
        if clock is not None:
            ann_clock.stamp(item, clock, key, tick)
        try:
            with urllib.request.urlopen(url, timeout=5) as response:
                raw = response.read(1048577)
            if len(raw) > 1048576:
                raise ValueError('response too large')
            obj = json.loads(raw)
            if not isinstance(obj, dict) or obj.get('schema') != 'lora.topology.v1':
                raise ValueError('unexpected topology')
            item['status'] = 'ok'
            item['topology'] = obj
        except Exception as e:
            item['status'] = 'unavailable'
            item['error_type'] = type(e).__name__
        line = (json.dumps(item, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8')
        files = list(root.glob('observations-*.jsonl'))
        if sum(p.stat().st_size for p in files) + len(line) > limit:
            print('storage limit reached; recording stopped; existing files preserved', flush=True)
            return 2
        target = root / ('observations-' + now.strftime('%Y%m%d-%H') + '.jsonl')
        if clock is not None:
            # A restart must never append to an incomplete tail left by a power cut.
            target = root / f'observations-boot-{key}-{tick // 3600000000:06d}-{session}.jsonl'
        fd = os.open(str(target), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        with os.fdopen(fd, 'ab') as f:
            f.write(line)
            f.flush()
            os.fsync(f.fileno())
        time.sleep(max(0, interval - (time.monotonic() - begin)))
    return 0

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--directory', required=True)
    parser.add_argument('--url', default='http://127.0.0.1:8780/api/v1/lora/topology')
    parser.add_argument('--interval', type=float, default=5)
    parser.add_argument('--limit-mb', type=int, default=1024)
    args = parser.parse_args()
    if args.interval < 1 or args.limit_mb < 1:
        parser.error('invalid interval or size limit')
    return record(args.directory, args.url, args.limit_mb * 1024 * 1024, args.interval)

if __name__ == '__main__':
    raise SystemExit(main())
