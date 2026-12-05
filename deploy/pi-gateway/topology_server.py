"""Serve the LoRa topology of our EoRa nodes from the RHF2S008 packet forwarder.

Listens to the Semtech UDP protocol the gateway speaks (PUSH_DATA on 1680), decodes the
LRN1 frames our firmware emits, and exposes the same `lora.topology.v1` JSON the Studio
already consumes. Non-LRN1 traffic on the same channel (other vendors' nodes) is counted
and ignored instead of being shown as ours.

    python -m tools.mid_baseline.gateway_probe.topology_server --port 8780
    # then point the Studio's "网关地址" at http://127.0.0.1:8780
"""
import argparse
import base64
import binascii
import collections
from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path
import re
import socket
import struct
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LRN1_STATES = ("lost", "heard", "bidirectional")
STALE_AFTER_MS = 30000         # a node silent this long is shown as stale
# A node silent longer than this is no longer part of the topology. Stale keeps a node
# visible for half a minute; retention is about not replaying yesterday's fleet.
RETENTION_MS = 300000            # 5 min default
GATEWAY_OBSERVE_S = 30      # a gateway silent this long is not observed
PULL_ENDPOINT_TTL_S = 30
TX_ACK_TIMEOUT_S = 30
TX_TOKEN_QUARANTINE_S = 120
TX_PENDING_LIMIT = 64
TX_TOKEN_RESERVATION_LIMIT = 4096

LEGACY_TX_CONFIG = {'freq': 470.5, 'rfch': 0, 'powe': 14, 'modu': 'LORA',
                    'datr': 'SF7BW125', 'codr': '4/5', 'ipol': False, 'ncrc': False}


def validate_tx_config(override=None, *, base=None):
    """Validate Semtech txpk fields without guessing a region or gateway range."""
    if override is None:
        override = {}
    if not isinstance(override, dict) or not set(override) <= set(LEGACY_TX_CONFIG):
        raise ValueError('tx_config must contain only supported txpk fields')
    if override and not {'freq', 'rfch'} <= set(override):
        raise ValueError('explicit tx_config requires both freq (MHz) and rfch')
    config = dict(LEGACY_TX_CONFIG if base is None else base)
    config.update(override)
    freq = config['freq']
    if type(freq) not in (int, float):
        raise ValueError('TX freq must be a finite MHz number')
    try:
        hz = Decimal(str(freq)) * 1000000
        if not hz.is_finite() or hz != hz.to_integral_value() or not 0 < hz <= 0xffffffff:
            raise ValueError('TX freq must be positive Hz-precision MHz within uint32')
    except InvalidOperation:
        raise ValueError('invalid TX frequency') from None
    if type(config['rfch']) is not int or config['rfch'] not in (0, 1):
        raise ValueError('TX rfch must be 0 or 1')
    if type(config['powe']) is not int or not -128 <= config['powe'] <= 127:
        raise ValueError('TX powe must be an integer dBm')
    if config['modu'] != 'LORA' or not isinstance(config['datr'], str) or not re.fullmatch(r'SF(?:5|6|7|8|9|10|11|12)BW(?:125|250|500)', config['datr']):
        raise ValueError('TX modulation/datarate invalid')
    if config['codr'] not in ('4/5', '4/6', '4/7', '4/8'):
        raise ValueError('TX coding rate invalid')
    if type(config['ipol']) is not bool or type(config['ncrc']) is not bool:
        raise ValueError('TX ipol and ncrc must be booleans')
    config['freq'] = int(hz) / 1000000
    return config

KNOWN_GATEWAYS = {"b827ebfffe32e2c1": "RHF2S008", "a4f00fe57b830000": "E870L-470"}   # friendly names only; identity comes from the wire


def log(*args):
    print(*args, flush=True)


def crc32(data):
    crc = 0xFFFFFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0xEDB88320 if crc & 1 else 0)
    return crc ^ 0xFFFFFFFF


def mac_text(raw):
    return ":".join("%02x" % b for b in raw)


# ---------------------------------------------------------------- downlink (LRC2 / LRA2)
# PULL_RESP uses the endpoint learned from the gateway's PULL_DATA. TX_ACK reports
# gateway scheduling; LRA2/LRA3 independently report the addressed node's result.
LRC2 = struct.Struct("<4sBBH6sHIIQIIII")
LRC3 = struct.Struct("<4sBBH6sHIIQI6sBB")
LRA3 = struct.Struct("<4sBBH6sHIIQIIII")
LRC3_MAX_PAYLOAD = 124


def build_command(target, target_boot, report_seq, operation, value, ttl_ms, cmd_id):
    """Encode one LRC2 command: it must anchor to a report the node actually sent."""
    op = {"echo": 1, "status": 2}.get(operation)
    if op is None:
        raise ValueError("operation must be echo or status")
    raw = LRC2.pack(b"LRC2", 1, op, 48, bytes.fromhex(target.replace(":", "")), 0,
                    target_boot, report_seq, cmd_id, ttl_ms, value, 0, 0)
    return raw[:-4] + struct.pack("<I", zlib.crc32(raw[:-4]))


def build_send_command(target, target_boot, report_seq, dst, payload, ttl_ms, cmd_id):
    """Encode one LRC3 business-send command: target node sends payload to dst."""
    if not isinstance(payload, bytes) or len(payload) > LRC3_MAX_PAYLOAD:
        raise ValueError("LRC3 payload must be bytes, length 0..124")
    raw_target = bytes.fromhex(target.replace(":", ""))
    raw_dst = bytes.fromhex(dst.replace(":", ""))
    if len(raw_target) != 6 or len(raw_dst) != 6 or raw_target == raw_dst or raw_dst[0] & 1:
        raise ValueError("LRC3 target/destination must be distinct unicast MACs")
    if not 1000 <= ttl_ms <= 60000:
        raise ValueError("LRC3 ttl must be 1000..60000 ms")
    header = LRC3.pack(b"LRC3", 1, 3, 48 + len(payload), raw_target, 0,
                       target_boot, report_seq, cmd_id, ttl_ms, raw_dst, len(payload), 0)
    raw = header + payload
    return raw + struct.pack("<I", zlib.crc32(raw))


def decode_receipt(raw):
    if not isinstance(raw, (bytes, bytearray)) or len(raw) != 48:
        raise ValueError("receipt must be exactly 48 bytes")
    if raw[:4] == b"LRA3":
        (magic, version, op, length, mac, flags, boot, seq, ident, status, packet_seq,
         reserved, crc) = LRA3.unpack(raw)
        if magic != b"LRA3" or version != 1 or op != 3 or length != 48 or reserved:
            raise ValueError("not an LRA3 receipt")
        if crc != zlib.crc32(raw[:-4]):
            raise ValueError("LRA3 CRC")
        return {
            "target": mac_text(mac), "target_boot": boot, "report_seq": seq,
            "cmd_id": "%016x" % ident, "operation": "send",
            "accepted": status == 2, "rejected": status == 3, "executed": False,
            "status": status, "packet_seq": packet_seq, "duplicate": bool(flags & 1),
        }
    (magic, version, op, length, mac, flags, boot, seq, ident, status, value, uptime,
     crc) = LRC2.unpack(raw)
    if magic != b"LRA2" or version != 1 or length != 48:
        raise ValueError("not an LRA2 receipt")
    if crc != zlib.crc32(raw[:-4]):
        raise ValueError("LRA2 CRC")
    return {
        "target": mac_text(mac), "target_boot": boot, "report_seq": seq,
        "cmd_id": "%016x" % ident, "operation": "echo" if op == 1 else "status",
        "executed": status == 2, "status": status, "value": value,
        "uptime_ms": uptime, "duplicate": bool(flags & 1),
    }


class Topology:
    def __init__(self, tx_config=None):
        self.lock = threading.Lock()
        self.tx_config = validate_tx_config(tx_config)
        self.tx_config_source = 'configured' if tx_config is not None else 'legacy_default'
        self.reports = {}          # observer mac -> decoded record
        self.row_hist = {}         # observer mac -> {rows: count}
        self.retired_boots = {}    # observer mac -> previously observed boots
        self.uplink_samples = {}   # bounded accepted sequence and receive-time samples
        self.labels = {}
        self.node_numbers = {}     # observer mac -> number learned from header byte 35
        self.frames = 0
        self.resets = 0        # recvfrom OSErrors recovered from
        self.pull_acks = 0      # legacy counter, not evidence of gateway downlink readiness
        self.pull_data_count = 0
        self.pull_acks_sent = 0
        self.last_push_version = None
        self.last_pull_version = None
        self.pull_ack_ok = False
        self.last_pull_mono = None
        self.pull_seen_mono = None
        self.pull_eui = None
        self.tx_pending = {}
        # Pending tokens have an infinite reservation; completed tokens cool down.
        self.tx_tokens = {}
        # A restarted process has lost its prior token history. Mark commands sent
        # in this window as potentially ambiguous without hiding gateway feedback.
        self.tx_ack_trust_after = time.monotonic() + TX_TOKEN_QUARANTINE_S
        self.worker_state = 'starting'
        self.worker_error = None
        self.last_worker_error = None
        self.last_ack_error = None
        self.worker_restarts = 0
        self.ack_errors = 0
        # Downlink: where the gateway last spoke to us, plus the commands we sent and the
        # receipts that came back.
        self.gateway_addr = None
        self.sock = None
        self.commands = []
        self.lrn1 = 0
        self.foreign = 0
        self.bad = 0
        self.last_rx = None
        self.last_rx_by = {}     # observer mac -> last frame time
        self.last_rx_monotonic = {}
        self.channel = None
        self.freq = None
        # Learned from the PUSH_DATA header of whichever gateway is actually sending, so a
        # replacement gateway needs no code change and the old one keeps working.
        self.gateway_eui = None
        self.last_gateway = None   # any datagram, including PULL_DATA keepalives

    def note_command(self, entry):
        self.commands.append(entry)
        del self.commands[:-64]

    def claim_receipt(self, receipt):
        """Match an LRA2 to the command that produced it."""
        for entry in reversed(self.commands):
            if (entry["cmd_id"] == receipt["cmd_id"] and
                    all(entry.get(k) == receipt.get(k) for k in
                        ("target", "target_boot", "report_seq", "operation")) and
                    entry.get("gateway_eui") == self.gateway_eui and
                    receipt.get("status") in (2, 3)):
                entry["receipt"] = receipt
                if receipt.get("operation") == "send":
                    entry["state"] = "accepted" if receipt.get("accepted") else "rejected"
                    entry["packet_seq"] = receipt.get("packet_seq")
                else:
                    entry["state"] = "executed" if receipt["executed"] else "rejected"
                return entry
        return None


    def gateway_name(self, eui=None):
        eui = (eui or self.gateway_eui or "").lower()
        return KNOWN_GATEWAYS.get(eui, "gateway-" + eui[-8:] if eui else "gateway")

    def note_reset(self):
        """Count a socket reset so a flapping link is visible instead of silent."""
        with self.lock:
            self.resets += 1

    def note_gateway(self, eui):
        """Called once per PUSH_DATA with the 8-byte EUI from the packet header."""
        if not eui:
            return
        with self.lock:
            if self.gateway_eui != eui:
                if self.gateway_eui:
                    log("gateway changed %s -> %s" % (self.gateway_eui, eui))
                    # Reports and reception timestamps belong to the old gateway.
                    # PULL_DATA alone can announce a replacement before it forwards
                    # its first frame, so clear observations at identity change.
                    self.reports.clear()
                    self.retired_boots.clear()
                    self.uplink_samples.clear()
                    self.last_rx_by.clear()
                    self.last_rx_monotonic.clear()
                    self.node_numbers.clear()
                    self.last_rx = None
                    self.channel = None
                    self.freq = None
                    self.frames = self.lrn1 = self.foreign = self.bad = 0
                    self.gateway_addr = self.pull_eui = self.pull_seen_mono = None
                    self.pull_ack_ok = False
                    self.last_pull_mono = None
                    self.last_push_version = self.last_pull_version = None
                    retire_pending(self, "unknown_gateway_changed")
                else:
                    log("gateway %s (%s)" % (eui, self.gateway_name(eui)))
                self.gateway_eui = eui
            self.last_gateway = time.time()

    def ingest(self, pkt):
        """One rxpk dict from the gateway."""
        try:
            raw = base64.b64decode(pkt.get("data", ""))
        except (binascii.Error, ValueError):
            with self.lock:
                self.bad += 1
            return
        with self.lock:
            self.frames += 1
            if raw[:4] in (b"LRA2", b"LRA3") and len(raw) == 48:
                # A command receipt travels over the same radio path as the reports.
                try:
                    receipt = decode_receipt(raw)
                except ValueError:
                    self.bad += 1
                    return
                self.claim_receipt(receipt)
                return
            if len(raw) < 48 or raw[:4] != b"LRN1" or raw[4] != 44 or raw[5] != 20:
                self.foreign += 1        # not our firmware: another node on this channel
                return
            rows = raw[7]
            try:
                hist = self.row_hist.setdefault(raw[8:14].hex(), {})
                hist[rows] = hist.get(rows, 0) + 1
            except Exception:
                pass
            flags = raw[6]
            has_status = bool(flags & 0x08)
            has_gps = bool(flags & 0x10)
            expect = 48 + 20 * rows + (24 if has_status else 0) + (20 if has_gps else 0)
            if len(raw) != expect:
                self.bad += 1
                return
            if crc32(raw[:-4]) != struct.unpack("<I", raw[-4:])[0]:
                self.bad += 1
                return
            observer = mac_text(raw[8:14])
            boot = struct.unpack("<I", raw[14:18])[0]
            seq = struct.unpack("<I", raw[18:22])[0]
            snapshot_ms = struct.unpack("<Q", raw[22:30])[0]
            if not boot or not seq:
                self.bad += 1
                return
            previous = self.reports.get(observer)
            retired = self.retired_boots.get(observer, set())
            if boot in retired:
                return
            if previous:
                old = previous['report']
                if boot == old['observer_boot']:
                    if not 0 < ((seq - old['report_seq']) % 0xffffffff) < 0x80000000 or snapshot_ms < old['snapshot_at_ms']:
                        return
                else:
                    if len(retired) >= 256:
                        return
                    self.retired_boots.setdefault(observer, set()).add(old['observer_boot'])
                    self.uplink_samples.pop(observer, None)
            self.last_rx = time.time()
            self.channel = pkt.get("chan")
            self.freq = pkt.get("freq")
            # Age must be per observer: a single global timestamp makes a dead node
            # look as fresh as whichever node transmitted most recently.
            self.last_rx_by[observer] = time.time()
            self.last_rx_monotonic[observer] = time.monotonic()
            # Header byte 35 carries the device's own number, so names are learned from the
            # air and no roster file has to be maintained as the fleet grows.
            number = raw[35]
            if 1 <= number <= 255:
                self.node_numbers[observer] = number
            record = {
                "gateway_id": self.gateway_eui or "",
                "gateway_boot": 0,
                "report": {
                    "frame_schema": "LRN1",
                    "observer_id": observer,
                    "node_number": number if 1 <= number <= 255 else None,
                    "observer_boot": struct.unpack("<I", raw[14:18])[0],
                    "report_seq": struct.unpack("<I", raw[18:22])[0],
                    "snapshot_at_ms": struct.unpack("<Q", raw[22:30])[0],
                    "wifi_group": struct.unpack("<I", raw[30:34])[0],
                    "total_rows": raw[34],
                    "report_period_ms": struct.unpack("<I", raw[36:40])[0],
                    "tx_delay_ms": struct.unpack("<I", raw[40:44])[0],
                    "truncated": raw[34] > rows,
                    "neighbors": [],
                },
                "lora": {
                    "rssi_dbm": pkt.get("rssi"),
                    "snr_db": pkt.get("lsnr"),
                    "frequency_hz": int(round(float(pkt.get("freq", 0)) * 1e6)),
                    "channel": pkt.get("chan"),
                    "datarate": pkt.get("datr"),
                    "coding_rate": pkt.get("codr"),
                    "rf_chain": pkt.get("rfch"),
                },
                "pc_receive_age_ms": 0,
            }
            for i in range(rows):
                row = raw[44 + 20 * i:44 + 20 * (i + 1)]
                record["report"]["neighbors"].append({
                    "frame_rows": rows,
                    "peer_mac_raw": mac_text(row[0:6]),
                    "peer_id": mac_text(row[0:6]),
                    "peer_boot": struct.unpack("<I", row[6:10])[0],
                    # The viewer compares this field against the strings below, so emitting the raw
                    # byte silently disabled every lost/mutual classification.
                    "state": LRN1_STATES[row[10]] if row[10] < len(LRN1_STATES) else "unknown",
                    "valid": row[11],
                    "seen_age_ms": struct.unpack("<H", row[12:14])[0],
                    "ack_age_ms": struct.unpack("<H", row[14:16])[0] if row[11] & 0x01 else None,
                    "wifi_rssi_dbm": struct.unpack("b", row[16:17])[0] if row[11] & 0x02 else None,
                    "rssi_dbm": struct.unpack("b", row[16:17])[0] if row[11] & 0x02 else None,
                    "rf_age_ms": struct.unpack("<H", row[17:19])[0] if row[11] & 0x04 else None,
                    "wifi_channel": row[19] if row[11] & 0x08 else None,
                    "link_source": ("espnow", "wifi_host", "lora24")[row[18]] if row[18] < 3 else "unknown",
                })
            offset = 44 + 20 * rows
            if has_status:
                b = offset
                record["status"] = {
                    "reset_reason": raw[b],
                    "supply_mv": raw[b + 1] | (raw[b + 2] << 8),
                    "die_temp_c": struct.unpack("<b", raw[b + 3:b + 4])[0],
                    "heap_free_kb": raw[b + 4],
                    "queue_depth": raw[b + 5],
                    "tx_drops": raw[b + 6],
                    "routes": raw[b + 7],
                    "lora_tx_power_dbm": struct.unpack("<b", raw[b + 8:b + 9])[0],
                    "lora_sf": raw[b + 9],
                    "fault_flags": raw[b + 10],
                    "pi_flags": raw[b + 11],
                    "pi_cpu_temp_c": struct.unpack("<b", raw[b + 12:b + 13])[0],
                    "pi_load_x10": raw[b + 13],
                    "pi_mem_free_mb": raw[b + 14] | (raw[b + 15] << 8),
                    "pi_wifi_rssi": struct.unpack("<b", raw[b + 16:b + 17])[0],
                    "serial_errors": raw[b + 17],
                    "battery_pct": raw[b + 18],
                    "wifi_channel": raw[b + 19] or None,
                    # Bytes 20..23: low 4 bytes of the Pi WiFi adapter MAC (0 = no adapter).
                    "host_wifi_suffix": struct.unpack("<I", raw[b + 20:b + 24])[0],
                    "status_raw_hex": raw[b:b + 24].hex(),
                }
                record["report"]["status"] = record["status"]
                offset += 24
            if has_gps:
                b = offset
                gflags = raw[b]
                record["gps"] = {
                    "flags": gflags,
                    "valid": bool(gflags & 0x01),
                    "fix_3d": bool(gflags & 0x02),
                    "lat_e7": struct.unpack("<i", raw[b + 1:b + 5])[0],
                    "lon_e7": struct.unpack("<i", raw[b + 5:b + 9])[0],
                    "alt_m": struct.unpack("<h", raw[b + 9:b + 11])[0],
                    "speed_cms": raw[b + 11] | (raw[b + 12] << 8),
                    "heading_cdeg": raw[b + 13] | (raw[b + 14] << 8),
                    "sats": raw[b + 15],
                    "hdop_x10": raw[b + 16],
                    "vdop_x10": raw[b + 17],
                }
                record["report"]["gps"] = record["gps"]
            previous = self.reports.get(observer)
            same_boot = previous and previous['report']['observer_boot'] == record['report']['observer_boot']
            for block, present in (('status', has_status), ('gps', has_gps)):
                stamp = block + '_received_at_ms'
                if present:
                    record[stamp] = int(self.last_rx_by[observer] * 1000)
                elif same_boot and block in previous:
                    record[block] = previous[block]
                    record['report'][block] = previous[block]
                    record[stamp] = previous[stamp]
                else:
                    record['report'][block] = None
                    record[stamp] = None
            self.reports[observer] = record
            self.uplink_samples.setdefault(observer, collections.deque(maxlen=20)).append((seq, time.monotonic()))
            self.lrn1 += 1

    def snapshot(self):
        with self.lock:
            labels = dict(self.labels)
            # Learn from the wire, but never override a name a human put in the label file.
            for mac, num in self.node_numbers.items():
                labels.setdefault(mac, str(num))
            if self.gateway_eui:
                labels.setdefault(self.gateway_eui, self.gateway_name())
            now = time.time()
            rows = []
            expired = []
            for observer, rec in self.reports.items():
                item = json.loads(json.dumps(rec))
                seen = self.last_rx_by.get(observer)
                # Drop nodes that stopped reporting instead of replaying them forever.
                if not seen or (now - seen) * 1000 > RETENTION_MS:
                    expired.append(observer)
                    continue
                item["pc_receive_age_ms"] = int((now - seen) * 1000)
                for block in ('status', 'gps'):
                    stamp = item.get(block + '_received_at_ms')
                    item[block + '_age_ms'] = max(0, int(now * 1000) - stamp) if stamp is not None else None
                samples = self.uplink_samples.get(observer, ())
                quality = {'samples': len(samples), 'sequence_span': 1 if len(samples) == 1 else None, 'observed_fraction': None,
                           'last_interval_ms': None, 'max_interval_ms': None}
                if len(samples) >= 2:
                    steps = [(samples[i][0] - samples[i-1][0]) % 0xffffffff for i in range(1, len(samples))]
                    intervals = [max(0, int((samples[i][1] - samples[i-1][1]) * 1000)) for i in range(1, len(samples))]
                    span = 1 + sum(steps)
                    quality.update(sequence_span=span, observed_fraction=len(samples)/span,
                                   last_interval_ms=intervals[-1], max_interval_ms=max(intervals))
                item['uplink_quality'] = quality
                rows.append(item)
            # forget the expired observers for good
            for observer in expired:
                self.reports.pop(observer, None)
                self.last_rx_by.pop(observer, None)
                self.last_rx_monotonic.pop(observer, None)
                self.uplink_samples.pop(observer, None)
            # Fold a wifi-host row onto the node that owns that adapter: the USB adapter has
            # its own MAC, so without this the same board shows up twice in the viewer.
            # Neighbour rows live under item["report"]; older payloads kept them on the item.
            suffix_map = {}
            for _observer, _rec in self.reports.items():
                _st = (_rec.get("report") or {}).get("status") or _rec.get("status") or {}
                _sfx = _st.get("host_wifi_suffix") or 0
                if _sfx:
                    suffix_map["%08x" % _sfx] = _observer
            for _item in rows:
                _host = _item.get("report") if isinstance(_item.get("report"), dict) else _item
                _kept = []
                _seen = {}
                for _nb in _host.get("neighbors") or []:
                    _raw = _nb.get("peer_mac_raw") or _nb.get("peer_id") or ""
                    _key = _raw.replace(":", "")
                    _owner = suffix_map.get(_key[4:]) if len(_key) == 12 else None
                    if _owner and _raw[:8].lower() != _owner[:8].lower():
                        _nb["peer_id"] = _owner
                        _nb["link_source"] = "wifi_host"
                    _pid = _nb.get("peer_id")
                    _prev = _seen.get(_pid)
                    if _prev is None:
                        _seen[_pid] = _nb
                        _kept.append(_nb)
                    else:
                        _old = _prev.get("rssi_dbm")
                        _new = _nb.get("rssi_dbm")
                        if _new is not None and (_old is None or _new > _old):
                            _kept[_kept.index(_prev)] = _nb
                            _seen[_pid] = _nb
                _host["neighbors"] = _kept
            return {
                "schema": "lora.topology.v1",
                "source": "gateway_udp_lrn1",
                "labels": labels,
                "receiver": {
                    # A receiver that has not heard anything for the stale window must not keep claiming
                    # "receiving": that made a dead forwarder look healthy for hours.
                    "state": ("idle" if not self.last_rx else
                              "receiving" if (now - self.last_rx) * 1000 <= STALE_AFTER_MS else
                              "stale"),
                    "gateway_id": (self.gateway_eui or "").lower(),
                    # The viewer only uses a source when the gateway is provably talking to
                    # us; without these fields it reports "receiving" but is never selected.
                    "gateway_observed": bool(self.worker_state == 'running' and self.last_gateway
                                              and (now - self.last_gateway) <= GATEWAY_OBSERVE_S),
                    "retention_ms": RETENTION_MS,
                    "row_hist": self.row_hist,
                    "gateway_last_pull_age_ms": max(0, int((time.monotonic() - self.last_pull_mono) * 1000))
                                                 if self.last_pull_mono is not None else None,
                    "gateway_last_seen_age_ms": int((now - self.last_gateway) * 1000)
                                                 if self.last_gateway else None,
                    "gateway_last_push_version": self.last_push_version,
                    "gateway_last_pull_version": self.last_pull_version,
                    "route_ready": route_ready(self),
                    "downlink_endpoint": ("%s:%d" % self.gateway_addr) if route_ready(self) else None,
                    "identity_verified": bool(self.gateway_eui),
                    "recent_threshold_ms": STALE_AFTER_MS,
                    "port": None,
                    "serial_open": False,
                    "last_rx_age_ms": int((now - self.last_rx) * 1000) if self.last_rx else None,
                    "channel": self.channel,
                    "frequency_hz": int(round(float(self.freq) * 1e6)) if self.freq else None,
                    "frames": self.frames,
                    "lrn1_frames": self.lrn1,
                    "foreign_frames": self.foreign,
                    "bad_frames": self.bad,
                    "socket_resets": self.resets,
                    "worker_state": self.worker_state,
                    "worker_error": self.worker_error,
                    "last_worker_error": self.last_worker_error,
                    "last_ack_error": self.last_ack_error,
                    "worker_restarts": self.worker_restarts,
                    "pull_acks": self.pull_acks,
                    "pull_data_count": self.pull_data_count,
                    "pull_acks_sent": self.pull_acks_sent,
                    "downlink_tx_config": dict(self.tx_config),
                    "downlink_tx_config_source": self.tx_config_source,
                    "ack_errors": self.ack_errors,
                },
                "reports": rows,
                "evidence": "decoded from gateway PUSH_DATA; CRC32 verified per frame",
            }


def claim_port(port):
    """Refuse to start when another process already owns the UDP port.

    With SO_REUSEADDR Windows lets a second socket bind the same UDP port, and the two then
    race for incoming datagrams, so half the frames vanish with no error anywhere. Binding
    once without SO_REUSEADDR makes that situation visible at startup instead.
    """
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.bind(("0.0.0.0", port))
    except OSError:
        return False
    finally:
        probe.close()
    return True


def route_ready(topology):
    """Caller holds topology.lock."""
    return bool(topology.worker_state == 'running' and topology.sock is not None and
                topology.gateway_addr is not None and topology.pull_eui == topology.gateway_eui and
                topology.last_pull_version == 2 and
                topology.pull_ack_ok and
                topology.pull_seen_mono is not None and
                time.monotonic() - topology.pull_seen_mono <= PULL_ENDPOINT_TTL_S)


def retire_token(topology, token, now):
    """Keep a used token unavailable for a bounded late-datagram window."""
    topology.tx_tokens[token] = now + TX_TOKEN_QUARANTINE_S


def retire_pending(topology, status):
    """Caller holds topology.lock; preserve tokens across socket/EUI changes."""
    now = time.monotonic()
    for token, pending in topology.tx_pending.items():
        pending["entry"]["gateway_tx_status"] = status
        retire_token(topology, token, now)
    topology.tx_pending.clear()


def expire_tx_pending(topology):
    """Caller holds topology.lock; a timeout is unknown, not delivery failure."""
    now = time.monotonic()
    for token, pending in list(topology.tx_pending.items()):
        if now >= pending["expires"]:
            pending["entry"]["gateway_tx_status"] = "unknown_timeout"
            del topology.tx_pending[token]
            retire_token(topology, token, now)
    for token, expires in list(topology.tx_tokens.items()):
        if expires <= now:
            del topology.tx_tokens[token]


def handle_tx_ack(topology, data, addr):
    if len(data) < 12:
        return
    try:
        if len(data) == 12:
            error = "NONE"
        else:
            error = json.loads(data[12:].decode("utf-8"))["txpk_ack"]["error"]
            if not isinstance(error, str) or not error:
                return
    except (ValueError, KeyError, TypeError, UnicodeError):
        return
    with topology.lock:
        expire_tx_pending(topology)
        pending = topology.tx_pending.get(data[1:3])
        if not pending or pending["eui"] != data[4:12].hex() or pending["addr"] != addr:
            return
        entry = pending["entry"]
        entry["gateway_tx_status"] = "accepted" if error == "NONE" else "rejected"
        entry["gateway_tx_error"] = error
        entry["gateway_tx_ack_at_ms"] = int(time.time() * 1000)
        entry["gateway_tx_ack_token"] = data[1:3].hex()
        entry["gateway_tx_ack_eui"] = data[4:12].hex()
        entry["gateway_tx_ack_endpoint"] = '%s:%d' % addr
        del topology.tx_pending[data[1:3]]
        retire_token(topology, data[1:3], time.monotonic())


def udp_loop(topology, port, stop, *, socket_factory=None):
    """Own the UDP socket, rebuilding it after errors without restarting HTTP."""
    delay = 0.25
    while not stop.is_set():
        sock = None
        try:
            sock = (socket_factory or socket.socket)(socket.AF_INET, socket.SOCK_DGRAM)
            # Exclusive bind: never share traffic with an unrelated listener.
            if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            if os.name == "nt":
                try:
                    sock.ioctl(0x9800000C, False)
                except (OSError, ValueError, AttributeError):
                    pass
            sock.bind(("0.0.0.0", port))
            sock.settimeout(0.5)
            with topology.lock:
                topology.sock = sock
                topology.worker_state = 'running'
                topology.worker_error = None
            while not stop.is_set():
                try:
                    data, addr = sock.recvfrom(65535)
                except socket.timeout:
                    continue
                delay = 0.25
                if len(data) < 12 or data[0] not in (1, 2):
                    continue
                version, token, mtype = data[0], data[1:3], data[3]
                if mtype == 5 and version == 2:
                    handle_tx_ack(topology, data, addr)
                    continue
                if mtype not in (0, 2):
                    continue
                topology.note_gateway(data[4:12].hex())
                if mtype == 2:
                    with topology.lock:
                        topology.gateway_addr = addr
                        topology.pull_eui = data[4:12].hex()
                        topology.pull_seen_mono = time.monotonic()
                        topology.last_pull_mono = topology.pull_seen_mono
                        topology.last_pull_version = version
                        topology.pull_ack_ok = False
                        topology.pull_data_count += 1
                else:
                    with topology.lock:
                        topology.last_push_version = version
                try:
                    sock.sendto(bytes([version]) + token + bytes([1 if mtype == 0 else 4]), addr)
                    if mtype == 2:
                        with topology.lock:
                            topology.pull_acks_sent += 1
                            topology.pull_ack_ok = True
                except OSError as exc:
                    # The received datagram remains valid even if its ACK cannot leave.
                    with topology.lock:
                        topology.ack_errors += 1
                        topology.last_ack_error = '%s: %s' % (type(exc).__name__, exc)
                if mtype == 0 and len(data) > 12:
                    try:
                        payload = json.loads(data[12:].decode('utf-8', 'replace'))
                        packets = payload.get('rxpk') or []
                        if isinstance(packets, dict):
                            packets = [packets]
                        if not isinstance(packets, list):
                            continue
                        for packet in packets:
                            if isinstance(packet, dict):
                                topology.ingest(packet)
                    except (ValueError, TypeError, AttributeError):
                        continue
        except Exception as exc:
            if not stop.is_set():
                with topology.lock:
                    topology.resets += 1
                    topology.worker_restarts += 1
                    topology.worker_state = 'recovering'
                    topology.worker_error = '%s: %s' % (type(exc).__name__, exc)
                    topology.last_worker_error = topology.worker_error
                    topology.last_gateway = None
                log('UDP receiver recovering: %s' % exc)
        finally:
            with topology.lock:
                if topology.sock is sock:
                    retire_pending(topology, "unknown_socket_closed")
                    topology.sock = None
                topology.gateway_addr = None
                topology.pull_eui = topology.pull_seen_mono = None
                topology.pull_ack_ok = False
                if stop.is_set():
                    topology.worker_state = 'stopped'
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
        if not stop.is_set():
            stop.wait(delay)
            delay = min(delay * 2, 5.0)
    with topology.lock:
        topology.worker_state = 'stopped'
        topology.sock = None
        topology.gateway_addr = None


def supervise_udp(topology, port, stop, *, worker_fn=udp_loop):
    """Restart an unexpectedly terminated worker; never restart on silence."""
    delay = 0.25
    while not stop.is_set():
        worker = threading.Thread(target=worker_fn, args=(topology, port, stop), daemon=True)
        worker.start()
        while worker.is_alive() and not stop.is_set():
            worker.join(0.5)
        if stop.is_set():
            worker.join(3)
            break
        with topology.lock:
            topology.worker_state = 'recovering'
            topology.worker_restarts += 1
            topology.worker_error = 'UDP worker exited unexpectedly'
            topology.last_worker_error = topology.worker_error
            topology.last_gateway = None
            topology.sock = None
            topology.gateway_addr = None
        log('UDP worker exited unexpectedly; restarting')
        stop.wait(delay)
        delay = min(delay * 2, 5.0)
    with topology.lock:
        topology.worker_state = 'stopped'


def send_command(topology, target, target_boot, report_seq, operation, value=0,
                 ttl_ms=10000, freq_hz=None, datr=None, dst=None, payload_hex=None,
                 *, rfch=None, tx_config=None):
    """Transmit one LRC2 or LRC3 command through the gateway.

    Returns a dict describing what was sent. The gateway must have spoken to us at least once
    so its address is known; otherwise there is nowhere to send the PULL_RESP.
    """
    if tx_config is not None and any(v is not None for v in (freq_hz, datr, rfch)):
        raise ValueError('provide tx_config or individual TX overrides, not both')
    if tx_config is None and any(v is not None for v in (freq_hz, datr, rfch)):
        if freq_hz is not None and (type(freq_hz) is not int or not 0 < freq_hz <= 0xffffffff):
            raise ValueError('freq_hz must be a positive integer Hz')
        tx_config = dict(freq=topology.tx_config['freq'] if freq_hz is None else freq_hz / 1e6,
                         rfch=topology.tx_config['rfch'] if rfch is None else rfch)
        if datr is not None:
            tx_config['datr'] = datr
    chosen = validate_tx_config(tx_config, base=topology.tx_config)
    cmd_id = int.from_bytes(os.urandom(8), "big") or 1
    if operation == "send":
        if not isinstance(dst, str) or not isinstance(payload_hex, str):
            raise ValueError("send requires dst and payload_hex")
        try:
            payload = bytes.fromhex(payload_hex)
        except ValueError as exc:
            raise ValueError("payload_hex must contain complete bytes") from exc
        frame = build_send_command(target, target_boot, report_seq, dst, payload, ttl_ms, cmd_id)
    else:
        frame = build_command(target, target_boot, report_seq, operation, value, ttl_ms, cmd_id)
    txpk = dict(chosen, imme=True, size=len(frame), data=base64.b64encode(frame).decode("ascii"))
    body = json.dumps({"txpk": txpk}, separators=(",", ":")).encode("ascii")
    with topology.lock:
        expire_tx_pending(topology)
        now = time.monotonic()
        if not route_ready(topology):
            raise RuntimeError("接收服务未就绪或网关下行端点已过期，不能下发命令")
        record = topology.reports.get(target)
        received = topology.last_rx_monotonic.get(target)
        if (ttl_ms <= 0 or not record or received is None or
                record['report']['observer_boot'] != target_boot or
                record['report']['report_seq'] != report_seq or
                now - received >= ttl_ms / 1000):
            raise ValueError("target LRN1 anchor missing, changed or expired")
        if len(topology.tx_pending) >= TX_PENDING_LIMIT:
            raise RuntimeError("too many outstanding gateway acknowledgements")
        if len(topology.tx_tokens) >= TX_TOKEN_RESERVATION_LIMIT:
            raise RuntimeError("gateway token cooldown capacity reached; try later")
        start = int.from_bytes(os.urandom(2), 'big')
        for offset in range(65536):
            token = ((start + offset) % 65536).to_bytes(2, 'big')
            if token not in topology.tx_tokens:
                break
        else:
            raise RuntimeError("unable to allocate gateway token")
        addr = topology.gateway_addr
        entry = {
            "cmd_id": "%016x" % cmd_id, "target": target, "target_boot": target_boot,
            "report_seq": report_seq, "operation": operation, "value": value,
            "ttl_ms": ttl_ms, "frame_hex": frame.hex(), "sent_at_ms": int(time.time() * 1000),
            "gateway": addr[0], "gateway_eui": topology.gateway_eui, "state": "sent", "receipt": None,
            "gateway_endpoint": '%s:%d' % addr, "gateway_tx_token": token.hex(),
            "txpk": {k: v for k, v in txpk.items() if k != 'data'},
            "tx_config_source": 'request' if tx_config is not None else topology.tx_config_source,
            "gateway_tx_status": "pending", "gateway_tx_error": None,
            "gateway_tx_restart_window": now < topology.tx_ack_trust_after,
            "dst": dst, "payload_hex": payload_hex, "payload_bytes": len(bytes.fromhex(payload_hex)) if payload_hex else 0,
        }
        topology.note_command(entry)
        topology.tx_tokens[token] = float('inf')
        topology.tx_pending[token] = {"entry": entry, "addr": addr, "eui": topology.gateway_eui,
                                      "expires": now + TX_ACK_TIMEOUT_S}
        try:
            topology.sock.sendto(bytes([2]) + token + bytes([3]) + body, addr)
        except OSError:
            del topology.tx_pending[token]
            retire_token(topology, token, time.monotonic())
            entry['state'] = 'send_error'
            entry['gateway_tx_status'] = 'not_sent'
            raise
    return entry


def _read_json(handler):
    length = int(handler.headers.get("Content-Length") or 0)
    if not length:
        return {}
    return json.loads(handler.rfile.read(length).decode("utf-8"))



def handler_for(topology):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):                                # noqa: N802 - stdlib naming
            if self.path.split("?")[0] == "/api/v1/lora/commands":
                with topology.lock:
                    expire_tx_pending(topology)
                    body = json.dumps({
                        "schema": "lora.commands.v1",
                        "gateway_addr": ("%s:%d" % topology.gateway_addr)
                                        if topology.gateway_addr else None,
                        "commands": list(reversed(topology.commands))[:20],
                    }, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if self.path.split("?")[0] in ("/api/v1/lora/topology", "/"):
                body = json.dumps(topology.snapshot(), ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(404)
                self.end_headers()

        def do_POST(self):                               # noqa: N802 - stdlib naming
            if self.path.split("?")[0] != "/api/v1/lora/command":
                self.send_response(404)
                self.end_headers()
                return
            try:
                body = _read_json(self)
                if 'tx_config' in body and not isinstance(body['tx_config'], dict):
                    raise ValueError('tx_config must be an object')
                if 'tx_config' in body and not {'freq', 'rfch'} <= set(body['tx_config']):
                    raise ValueError('explicit tx_config requires both freq and rfch')
                operation = body.get("operation", "echo")
                target = str(body["target"]).lower()
                if operation == "send":
                    with topology.lock:
                        record = topology.reports.get(target)
                    if not record:
                        raise ValueError("target has no recent LRN1 report; cannot anchor LRC3")
                    report = record["report"]
                    target_boot, report_seq = int(report["observer_boot"]), int(report["report_seq"])
                    entry = send_command(
                        topology,
                        target=target,
                        target_boot=target_boot,
                        report_seq=report_seq,
                        operation="send",
                        ttl_ms=int(body.get("ttl_ms", 10000)),
                        dst=str(body["dst"]).lower(),
                        payload_hex=str(body["payload_hex"]),
                        tx_config=body.get("tx_config"),
                    )
                else:
                    entry = send_command(
                        topology,
                        target=target,
                        target_boot=int(body["target_boot"]),
                        report_seq=int(body["report_seq"]),
                        operation=operation,
                        value=int(body.get("value", 0)),
                        ttl_ms=int(body.get("ttl_ms", 10000)),
                        tx_config=body.get("tx_config"),
                    )
                payload = json.dumps({"ok": True, "command": entry}, ensure_ascii=False).encode("utf-8")
                code = 200
            except Exception as exc:
                payload = json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False).encode("utf-8")
                code = 400
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):                    # keep the console quiet
            pass

    return Handler


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--udp-port", type=int, default=1680)
    ap.add_argument("--port", type=int, default=8780)
    ap.add_argument("--labels", help="JSON file mapping MAC to a display name")
    ap.add_argument("--tx-config", default=os.environ.get('LORA_TX_CONFIG'),
                    help="JSON TX config path (or LORA_TX_CONFIG); frequency in MHz and rfch required")
    a = ap.parse_args()
    # A receiver that does not own the UDP port is worse than no receiver: the page stays
    # "empty" while frames are actually arriving somewhere else.
    tx_config = None
    if a.tx_config:
        try:
            tx_config = json.loads(Path(a.tx_config).read_text(encoding='utf-8-sig'))
            if not isinstance(tx_config, dict) or not {'freq', 'rfch'} <= set(tx_config):
                raise ValueError('config requires freq and rfch')
            validate_tx_config(tx_config)
        except (OSError, ValueError, TypeError) as exc:
            ap.error('invalid TX configuration: %s' % exc)
    topology = Topology(tx_config)
    if a.labels:
        topology.labels.update(json.loads(open(a.labels, encoding="utf-8").read()))
    stop = threading.Event()
    server = ThreadingHTTPServer(("127.0.0.1", a.port), handler_for(topology))
    worker = threading.Thread(target=supervise_udp, args=(topology, a.udp_port, stop), daemon=True)
    worker.start()
    print(json.dumps({"status": "ready", "http": f"http://127.0.0.1:{a.port}/api/v1/lora/topology",
                      "udp": a.udp_port, "identity": "learned from PUSH_DATA header",
                      "downlink_tx_config": topology.tx_config,
                      "downlink_tx_config_source": topology.tx_config_source}), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.server_close()
        worker.join(3)


if __name__ == "__main__":
    main()
