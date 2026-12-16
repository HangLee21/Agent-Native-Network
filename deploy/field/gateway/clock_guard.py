"""RHF clock supervisor. ntpd remains the only process adjusting the system clock."""
import concurrent.futures
import json
import os
from pathlib import Path
import socket
import statistics
import struct
import subprocess
import tempfile
import time

from ann_clock import MIN_US, MAX_US, boot_id, boot_us, anchor_path

STATE = Path('/var/lib/ann-clock')
# Independent operators. The first two addresses also work before DNS comes up.
SOURCES = ('203.107.6.88', '162.159.200.123')
FALLBACK = '0.debian.pool.ntp.org'
UNIX_DELTA = 2208988800
US = 1000000


def ntp_us(raw):
    if raw == bytes(8):
        raise ValueError('missing NTP timestamp')
    sec, frac = struct.unpack('!II', raw)
    if sec < UNIX_DELTA:
        sec += 1 << 32
    return (sec - UNIX_DELTA) * US + ((frac * US) >> 32)


def measure(packet, nonce, begin, end):
    if (len(packet) < 48 or packet[0] >> 6 == 3 or (packet[0] & 7) != 4
            or ((packet[0] >> 3) & 7) not in (3, 4) or not 1 <= packet[1] <= 15
            or packet[24:32] != nonce or not 0 <= end - begin <= 1250000):
        raise ValueError('bad time reply')
    received, sent = ntp_us(packet[32:40]), ntp_us(packet[40:48])
    if not MIN_US <= received <= sent < MAX_US or sent - received > end - begin + 10000:
        raise ValueError('bad server times')
    return (received + sent - begin - end) // 2


def probe(host):
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(1.5)
            sock.connect((host, 123))
            nonce = os.urandom(8)
            begin = boot_us()
            sock.send(b'\x23' + bytes(39) + nonce)
            packet = sock.recv(1024)
            end = boot_us()
            return sock.getpeername()[0], measure(packet, nonce, begin, end)
    except (OSError, ValueError):
        return None


def consensus(results):
    # Never count two names for the same server as two votes.
    samples = sorted(dict(r for r in results if r is not None).values())
    if len(samples) < 2:
        return None
    median = int(statistics.median(samples))
    cluster = [v for v in samples if abs(v - median) <= 250000]
    if len(cluster) < 2 or max(cluster) - min(cluster) > 300000:
        return None
    return int(statistics.median(cluster))


def reference():
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(SOURCES)) as pool:
        results = list(pool.map(probe, SOURCES))
    result = consensus(results)
    if result is None and any(results):
        return consensus(results + [probe(FALLBACK)])
    return result


def persist(root, key, tick, utc):
    if not (0 <= tick and MIN_US <= utc < MAX_US):
        raise ValueError('invalid clock')
    first = anchor_path(root, key, 'first')
    latest = anchor_path(root, key, 'latest')
    root.mkdir(mode=0o755, parents=True, exist_ok=True)
    value = dict(boot=key, tick_us=tick, utc_us=utc)
    if not first.exists():
        try:
            write_anchor(root, first, value, exclusive=True)
        except FileExistsError:
            pass
    write_anchor(root, latest, value, exclusive=False)


def write_anchor(root, path, value, exclusive):
    fd, name = tempfile.mkstemp(dir=root, prefix='.writing-')
    try:
        with os.fdopen(fd, 'w', encoding='ascii') as stream:
            json.dump(value, stream)
            stream.flush()
            if os.name == 'posix':
                os.fchmod(stream.fileno(), 0o644)
            os.fsync(stream.fileno())
        if exclusive:
            os.link(name, path)
        else:
            os.replace(name, path)
        if os.name != 'posix':
            return
        directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        Path(name).unlink(missing_ok=True)


class Supervisor:
    def __init__(self):
        self.bad = 0
        self.missing = 0
        self.last_repair = -10**15
        self.last_save = -10**15
        self.last_offset = None

    def decide(self, tick, wall, offset, running):
        """Do not use an unreachable source or one outlier to trigger a step."""
        if offset is None:
            self.bad = 0
            self.missing += 1
        else:
            self.missing = 0
            if self.last_offset is not None and abs(self.last_offset - offset) > US:
                self.bad = 0
            self.last_offset = offset
            self.bad = self.bad + 1 if abs(tick + offset - wall) > 1500000 else 0
        if tick - self.last_repair >= 300 * US and (not running or self.bad >= 2):
            self.last_repair = tick
            self.bad = 0
            return 'restart' if running else 'start'
        if offset is not None and abs(tick + offset - wall) <= 500000 and tick - self.last_save >= 3600 * US:
            self.last_save = tick
            return 'save'
        return 'none'


def service(*args):
    return subprocess.run(args, stdin=subprocess.DEVNULL, timeout=30, check=False).returncode


def run():
    key, state = boot_id(), Supervisor()
    delay = 5
    while True:
        try:
            offset = reference()
            running = service('/bin/systemctl', 'is-active', '--quiet', 'ntp.service') == 0
            tick, wall = boot_us(), time.time_ns() // 1000
            if offset is not None:
                persist(STATE, key, tick, tick + offset)
            action = state.decide(tick, wall, offset, running)
            delta = None if offset is None else (tick + offset - wall) // 1000
            rc = 0
            if action in ('restart', 'start'):
                rc = service('/bin/systemctl', action, 'ntp.service')
            elif action == 'save':
                rc = service('/sbin/fake-hwclock', 'save')
            print(json.dumps(dict(offset_ms=delta, ntp_action=action, exit_code=rc)), flush=True)
            if delta is None:
                delay = min(60, 5 * 2 ** min(4, state.missing - 1))
            else:
                delay = 60 if abs(delta) <= 1500 else 10
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            print('clock supervisor:', type(error).__name__, flush=True)
            delay = 30
        time.sleep(delay)


if __name__ == '__main__':
    run()
