"""Map Linux boot time to UTC without rewriting the append-only recording."""
import datetime as dt
import json
import os
from pathlib import Path
import re
import time
import uuid

UTC = dt.timezone.utc
EPOCH = dt.datetime(1970, 1, 1, tzinfo=UTC)
MIN_US, MAX_US = 1577836800_000000, 4102444800_000000
HOLDOVER_US = 6 * 3600_000000
RECHECK_US = 180_000000
FIELD = 'gateway_clock'


class WaitingForTime(ValueError):
    def __init__(self):
        super().__init__('waiting for trusted gateway time')


def boot_id():
    return uuid.UUID(Path('/proc/sys/kernel/random/boot_id').read_text().strip()).hex


def boot_us():
    return time.clock_gettime_ns(time.CLOCK_BOOTTIME) // 1000


def clock_dir():
    return Path(os.environ['ANN_CLOCK_DIR']) if 'ANN_CLOCK_DIR' in os.environ else None


def checked_id(key):
    if not isinstance(key, str) or not re.fullmatch('[a-f0-9]{32}', key):
        raise ValueError('bad boot identity')
    return key


def anchor_path(root, key, name):
    if name not in ('first', 'latest'):
        raise ValueError('bad anchor')
    return root / (checked_id(key) + '.' + name + '.json')


def read_anchor(root, key, name):
    try:
        a = json.loads(anchor_path(root, key, name).read_bytes())
    except FileNotFoundError:
        return None
    if (not isinstance(a, dict) or a.get('boot') != key or
            type(a.get('tick_us')) is not int or a['tick_us'] < 0 or
            type(a.get('utc_us')) is not int or not MIN_US <= a['utc_us'] < MAX_US):
        raise ValueError('invalid UTC anchor')
    return a


def project(a, tick):
    value = a['utc_us'] + tick - a['tick_us']
    if not MIN_US <= value < MAX_US:
        raise ValueError('projected time out of range')
    return value


def live_ms(root, key, tick):
    try:
        a = read_anchor(root, key, 'latest')
    except (OSError, ValueError):
        raise WaitingForTime() from None
    if not a or not 0 <= tick - a['tick_us'] <= HOLDOVER_US:
        raise WaitingForTime()
    return project(a, tick) // 1000


def stamp(record, root, key, tick):
    """Record even with no UTC or a damaged anchor. Never discard a measurement."""
    data = dict(version=1, boot=checked_id(key), tick_us=tick,
                wall_at=record['observed_at'], basis='pending')
    record[FIELD] = data
    try:
        a = read_anchor(root, key, 'latest')
        if a and tick >= a['tick_us']:
            apply(record, a)
    except (ValueError, OSError):
        return


def apply(record, anchor):
    data = record[FIELD]
    if anchor['boot'] != data['boot']:
        raise ValueError('boot mismatch')
    tick = data['tick_us']
    gap = tick - anchor['tick_us']
    value = project(anchor, tick)
    record['observed_at'] = (EPOCH + dt.timedelta(microseconds=value)).isoformat()
    data.update(basis='backfill' if gap < 0 else 'holdover' if gap > RECHECK_US else 'ntp',
                anchor_tick_us=anchor['tick_us'], anchor_utc_us=anchor['utc_us'],
                estimated=True)


def for_archive(line, root):
    """A retried pending line always uses the immutable FIRST anchor of its boot."""
    if b'"gateway_clock"' not in line:
        return line
    record = json.loads(line)
    if FIELD not in record:
        return line
    data = record[FIELD]
    if (not isinstance(data, dict) or data.get('version') != 1 or
            type(data.get('tick_us')) is not int or data['tick_us'] < 0):
        raise ValueError('invalid clock data')
    key = checked_id(data.get('boot'))
    if data.get('basis') in ('ntp', 'holdover', 'backfill'):
        return line
    if data.get('basis') != 'pending':
        raise ValueError('invalid clock basis')
    if root is None:
        raise WaitingForTime()
    a = read_anchor(root, key, 'first')
    if a is None:
        raise WaitingForTime()
    apply(record, a)
    return (json.dumps(record, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
            + '\n').encode('utf-8')
