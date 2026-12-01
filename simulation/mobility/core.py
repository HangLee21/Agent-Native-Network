"""Mobility-aware link simulation for the LoRa mesh, driven by a shared clock.

The point is to reproduce, offline, what the field setup shows on screen: nodes
move (fake GPS), links appear and disappear with distance and occlusion, and the
source-route path changes with them. Scenarios emit two kinds of telemetry:

  * LRN1 frames over UDP to the gateway receiver, so the topology view shows the
    real neighbour rows and link edges;
  * packet records over HTTP, so the packet view can animate an actual A->C->B.

Everything shares one clock, so "lost packets" and "recovery time" are exact.
"""

from __future__ import annotations

import base64
import json
import math
import struct
import time
import urllib.error
import urllib.request
import zlib
from dataclasses import dataclass, field

LRN1_MAGIC = b"LRN1"
LRN1_HEADER = 44
LRN1_ROW = 20
LRN1_STATUS = 24
LRN1_GPS = 20
LRN1_STATES = ("lost", "oneway", "bidirectional")
# LRN1 row flags
ROW_ACK, ROW_RSSI, ROW_RF, ROW_CHANNEL = 1, 2, 4, 8


# --------------------------------------------------------------------------- clock
@dataclass
class Clock:
    """One virtual clock for every node, advanced explicitly by the scenario."""

    now_ms: int = 0

    def advance(self, ms: int) -> int:
        self.now_ms += int(ms)
        return self.now_ms


# --------------------------------------------------------------------------- links
@dataclass
class Obstacle:
    """An axis-aligned wall segment: packets crossing it are blocked."""

    x0: float
    y0: float
    x1: float
    y1: float

    def blocks(self, ax: float, ay: float, bx: float, by: float) -> bool:
        return _segments_cross((ax, ay), (bx, by), (self.x0, self.y0), (self.x1, self.y1))


def _segments_cross(p1, p2, p3, p4) -> bool:
    def orient(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

    d1, d2 = orient(p3, p4, p1), orient(p3, p4, p2)
    d3, d4 = orient(p1, p2, p3), orient(p1, p2, p4)
    return ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0))


@dataclass
class LinkModel:
    """Range plus occlusion. Same units as the scenario coordinates (metres)."""

    range_m: float = 220.0
    obstacles: list[Obstacle] = field(default_factory=list)
    rssi_at_1m: float = -35.0
    path_loss: float = 22.0          # dB per decade, free-space-ish for 2.4G

    def rssi(self, ax, ay, bx, by) -> float | None:
        d = math.dist((ax, ay), (bx, by))
        if d > self.range_m:
            return None
        for wall in self.obstacles:
            if wall.blocks(ax, ay, bx, by):
                return None
        return self.rssi_at_1m - self.path_loss * math.log10(max(d, 1.0))


# --------------------------------------------------------------------------- nodes
@dataclass
class Node:
    """A board plus the body it is mounted on (drone or dog)."""

    mac: str
    number: int
    x: float
    y: float
    boot: int = 1
    role: str = "node"           # node | relay | dog
    label: str = ""

    @property
    def raw_mac(self) -> bytes:
        return bytes.fromhex(self.mac.replace(":", ""))

    def move_to(self, x: float, y: float) -> None:
        self.x, self.y = float(x), float(y)

    def move_by(self, dx: float, dy: float) -> None:
        self.x += dx
        self.y += dy


# --------------------------------------------------------------------------- routing
@dataclass
class Route:
    path: list[str]              # mac sequence, origin first

    @property
    def hops(self) -> int:
        return len(self.path) - 1


class Mesh:
    """Neighbour discovery and source-route selection over the link model."""

    def __init__(self, nodes: list[Node], links: LinkModel, clock: Clock):
        self.nodes = {n.mac: n for n in nodes}
        self.links = links
        self.clock = clock
        self.routes: dict[tuple[str, str], Route] = {}
        self.neighbours: dict[str, dict[str, float]] = {}   # mac -> {peer mac: rssi}
        self.refresh_neighbours()

    # -- neighbour table ----------------------------------------------------
    def refresh_neighbours(self) -> None:
        table: dict[str, dict[str, float]] = {m: {} for m in self.nodes}
        for a in self.nodes.values():
            for b in self.nodes.values():
                if a.mac == b.mac:
                    continue
                rssi = self.links.rssi(a.x, a.y, b.x, b.y)
                if rssi is not None:
                    table[a.mac][b.mac] = rssi
        self.neighbours = table

    def reachable(self, a: str, b: str) -> bool:
        return b in self.neighbours.get(a, {})

    # -- routing ------------------------------------------------------------
    def discover(self, src: str, dst: str) -> Route | None:
        """Breadth-first hop minimisation, the same preference the router uses."""
        self.refresh_neighbours()
        prev: dict[str, str | None] = {src: None}
        queue = [src]
        while queue:
            cur = queue.pop(0)
            if cur == dst:
                break
            for peer in sorted(self.neighbours.get(cur, {})):
                if peer not in prev:
                    prev[peer] = cur
                    queue.append(peer)
        if dst not in prev:
            self.routes.pop((src, dst), None)
            return None
        path, cur = [], dst
        while cur is not None:
            path.append(cur)
            cur = prev[cur]
        path.reverse()
        route = Route(path)
        self.routes[(src, dst)] = route
        return route

    def route_or_discover(self, src: str, dst: str) -> Route | None:
        route = self.routes.get((src, dst))
        if route and all(self.reachable(a, b) for a, b in zip(route.path, route.path[1:])):
            return route
        return self.discover(src, dst)


# --------------------------------------------------------------------------- LRN1 encoding
def encode_row(peer: Node, rssi: float, now_ms: int, seen_ms: int, source: int) -> bytes:
    r = bytearray(LRN1_ROW)
    r[0:6] = peer.raw_mac
    struct.pack_into("<I", r, 6, peer.boot)
    r[10] = 2                                   # bidirectional
    r[11] = ROW_ACK | ROW_RSSI | ROW_RF
    struct.pack_into("<H", r, 12, min(seen_ms, 0xFFFF))
    struct.pack_into("<H", r, 14, min(seen_ms, 0xFFFF))
    struct.pack_into("<b", r, 16, max(-128, min(0, int(round(rssi)))))
    struct.pack_into("<H", r, 17, min(seen_ms, 0xFFFF))
    r[18] = source                              # espnow | wifi_host | lora24
    r[19] = 11
    return bytes(r)


def encode_status(wifi_suffix: int, node_number: int) -> bytes:
    s = bytearray(LRN1_STATUS)
    s[0] = 1                     # reset_reason: normal boot
    struct.pack_into("<H", s, 1, 3300)
    struct.pack_into("<b", s, 3, 35)
    s[4] = 78                    # heap KB
    struct.pack_into("<b", s, 8, 15)
    s[9] = 7
    s[19] = 11                   # wifi channel
    struct.pack_into("<I", s, 20, wifi_suffix & 0xFFFFFFFF)
    return bytes(s)


def encode_gps(x: float, y: float, heading_deg: float, speed_cms: int) -> bytes:
    """Fake GPS: a local metric plane mapped to a small lat/lon window."""
    lat_e7 = int((39.9990 + y / 111_320.0) * 1e7)
    lon_e7 = int((116.3260 + x / 85_000.0) * 1e7)
    g = bytearray(LRN1_GPS)
    g[0] = 0x03                                # valid | fix_3d
    struct.pack_into("<i", g, 1, lat_e7)
    struct.pack_into("<i", g, 5, lon_e7)
    struct.pack_into("<h", g, 9, 40)
    struct.pack_into("<H", g, 11, max(0, min(speed_cms, 0xFFFF)))
    struct.pack_into("<H", g, 13, int(heading_deg * 100) % 36000)
    g[15] = 11
    g[16] = 9
    g[17] = 12
    return bytes(g)


def encode_lrn1(node: Node, mesh: Mesh, now_ms: int, seq: int, *, with_status=True,
                with_gps=True, source=0) -> bytes:
    peers = mesh.neighbours.get(node.mac, {})
    rows = [encode_row(mesh.nodes[m], r, now_ms, 500, source) for m, r in sorted(peers.items())]
    flags = (0x08 if with_status else 0) | (0x10 if with_gps else 0)
    head = bytearray(LRN1_HEADER)
    head[0:4] = LRN1_MAGIC
    head[4] = LRN1_HEADER
    head[5] = LRN1_ROW
    head[6] = flags
    head[7] = len(rows)
    head[8:14] = node.raw_mac
    struct.pack_into("<I", head, 14, node.boot)
    struct.pack_into("<I", head, 18, seq)
    struct.pack_into("<Q", head, 22, now_ms)
    struct.pack_into("<I", head, 30, 1)
    head[34] = len(rows)
    head[35] = node.number
    struct.pack_into("<I", head, 36, 10_000)
    struct.pack_into("<I", head, 40, 0)
    body = bytes(head) + b"".join(rows)
    if with_status:
        body += encode_status(_wifi_suffix(node), node.number)
    if with_gps:
        body += encode_gps(node.x, node.y, 0.0, 0)
    return body + struct.pack("<I", zlib.crc32(body))


def _wifi_suffix(node: Node) -> int:
    tail = node.raw_mac[2:6]
    return int.from_bytes(tail, "big")


# --------------------------------------------------------------------------- emitters
class Lrn1Emitter:
    """Push synthetic LRN1 frames into the real gateway receiver over UDP."""

    def __init__(self, host="127.0.0.1", port=1680, gateway_eui="a4f00fe57b830000"):
        self.addr = (host, port)
        self.eui = bytes.fromhex(gateway_eui)
        self.sent = 0

    def push(self, frame: bytes, token=0x0001, freq=470.5, datr="SF7BW125") -> None:
        import socket

        rxpk = {
            "time": time.strftime("%Y-%m-%dT%H:%M:%S.000000Z", time.gmtime()),
            "tmst": int(time.time() * 1000) & 0xFFFFFFFF,
            "chan": 1, "rfch": 0, "freq": freq, "stat": 1,
            "modu": "LORA", "datr": datr, "codr": "4/5", "rssi": -50, "lsnr": 9.0,
            "size": len(frame), "data": base64.b64encode(frame).decode("ascii"),
        }
        body = json.dumps({"rxpk": [rxpk]}, separators=(",", ":")).encode("ascii")
        packet = bytes([2]) + struct.pack("<H", token) + bytes([0]) + self.eui + body
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.sendto(packet, self.addr)
            self.sent += 1
        finally:
            sock.close()


class RecordEmitter:
    """Post packet records so the packet view can draw the observed path."""

    def __init__(self, url="http://127.0.0.1:8794/api/v1/records"):
        self.url = url
        self.sent = 0
        self.error: str | None = None

    def push(self, observer: str, records: list[dict]) -> None:
        body = json.dumps({"observer": observer, "records": records}).encode("utf-8")
        request = urllib.request.Request(self.url, data=body, method="POST",
                                         headers={"Content-Type": "application/json"})
        try:
            urllib.request.urlopen(request, timeout=4).read()
            self.sent += len(records)
            self.error = None
        except (urllib.error.URLError, OSError) as exc:
            self.error = str(exc)


# --------------------------------------------------------------------------- traffic
@dataclass
class Packet:
    origin: str
    dst: str
    seq: int
    payload: bytes
    sent_at_ms: int
    path: list[str] = field(default_factory=list)
    delivered_at_ms: int | None = None

    @property
    def sha256(self) -> str:
        import hashlib

        return hashlib.sha256(self.payload).hexdigest()

    @property
    def text(self) -> str:
        return self.payload.decode("utf-8", "replace")


def record_for(packet: Packet, kind: str, observer: str, at_ms: int, hop: int) -> dict:
    """Shape one board record the way /api/v1/records expects it."""
    names = ("source_admitted", "source_submitted", "relay_received",
             "relay_submitted", "destination_received")
    assert kind in names
    return {
        "cursor": at_ms // 100 + hop,
        "at_ms": at_ms,
        "kind": kind,
        "origin": packet.origin,
        "dst": packet.dst,
        "origin_boot": 1,
        "seq": packet.seq,
        "segment": 1,
        "payload_hex": packet.payload.hex(),
        "observer": observer,
    }
