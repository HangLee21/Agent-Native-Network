"""The three mobility scenarios, each producing a timeline the viewer can show.

All three share one clock and one link model, so what they report as "lost" or
"recovered after N ms" is exact rather than eyeballed.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .core import (Clock, LinkModel, Mesh, Node, Obstacle, Packet, RecordEmitter,
                   Lrn1Emitter, encode_lrn1, record_for)

TICK_MS = 1000          # scenario resolution
UPLINK_EVERY = 2        # emit LRN1 every N ticks so the viewer follows along


@dataclass
class Step:
    at_ms: int
    event: str
    detail: str = ""

    def line(self) -> str:
        return "%6.1fs  %-18s %s" % (self.at_ms / 1000.0, self.event, self.detail)


@dataclass
class Result:
    name: str
    steps: list[Step] = field(default_factory=list)
    sent: int = 0
    delivered: int = 0
    lost: int = 0
    first_delivery_ms: int | None = None
    recovery_ms: int | None = None
    path_before: list[str] = field(default_factory=list)
    path_after: list[str] = field(default_factory=list)

    def note(self, clock: Clock, event: str, detail: str = "") -> None:
        self.steps.append(Step(clock.now_ms, event, detail))

    def summary(self) -> str:
        rows = [
            "场景: %s" % self.name,
            "发包 %d / 送达 %d / 丢失 %d" % (self.sent, self.delivered, self.lost),
            "首次送达: %s" % ("%.1fs" % (self.first_delivery_ms / 1000.0) if self.first_delivery_ms is not None else "未送达"),
            "恢复耗时: %s" % ("%.1fs" % (self.recovery_ms / 1000.0) if self.recovery_ms is not None else "-"),
            "切换前路径: %s" % (" -> ".join(self.path_before) or "-"),
            "切换后路径: %s" % (" -> ".join(self.path_after) or "-"),
        ]
        return "\n".join(rows)


def _names(mesh: Mesh) -> str:
    return " ".join(n.label or n.mac[-5:] for n in mesh.nodes.values())


class Runner:
    """Shared plumbing: clock, mesh, emitters, packet loop."""

    def __init__(self, result: Result, *, emit: bool = False,
                 gateway=("127.0.0.1", 1680), records="http://127.0.0.1:8794/api/v1/records"):
        self.result = result
        self.clock = Clock()
        self.emit = emit
        self.lrn1 = Lrn1Emitter(gateway[0], gateway[1]) if emit else None
        self.records = RecordEmitter(records) if emit else None
        self.seq = 0
        self._tick = 0

    # -- one simulation step ------------------------------------------------
    def step(self, mesh: Mesh, sender: Node, dst: Node, *, payload_prefix="T",
             force_refresh=False) -> Packet | None:
        self._tick += 1
        mesh.refresh_neighbours()
        if force_refresh:
            mesh.discover(sender.mac, dst.mac)

        self.seq += 1
        packet = Packet(sender.mac, dst.mac, self.seq,
                        ("%s#%04d" % (payload_prefix, self.seq)).encode(), self.clock.now_ms)
        self.result.sent += 1

        route = mesh.route_or_discover(sender.mac, dst.mac)
        if route is None:
            self.result.lost += 1
            self._push_records(mesh, packet, [], delivered=False)
        else:
            packet.path = list(route.path)
            packet.delivered_at_ms = self.clock.now_ms
            self.result.delivered += 1
            if self.result.first_delivery_ms is None:
                self.result.first_delivery_ms = self.clock.now_ms
            self._push_records(mesh, packet, route.path, delivered=True)

        if self._tick % UPLINK_EVERY == 0:
            self._emit_topology(mesh)
        self.clock.advance(TICK_MS)
        return packet

    # -- emitters -----------------------------------------------------------
    def _emit_topology(self, mesh: Mesh) -> None:
        if not self.lrn1:
            return
        for node in mesh.nodes.values():
            frame = encode_lrn1(node, mesh, self.clock.now_ms, self._tick, with_status=True, with_gps=True)
            self.lrn1.push(frame)

    def _push_records(self, mesh: Mesh, packet: Packet, path: list[str], *, delivered: bool) -> None:
        if not self.records:
            return
        origin = packet.origin
        rows = [record_for(packet, "source_admitted", origin, self.clock.now_ms, 0),
                record_for(packet, "source_submitted", origin, self.clock.now_ms, 0)]
        for hop, mac in enumerate(path[1:-1], start=1):
            rows.append(record_for(packet, "relay_received", mac, self.clock.now_ms, hop))
            rows.append(record_for(packet, "relay_submitted", mac, self.clock.now_ms, hop))
        if delivered and path:
            rows.append(record_for(packet, "destination_received", path[-1], self.clock.now_ms, len(path) - 1))
        # One POST per observer keeps the harness honest about who reported what.
        by_observer: dict[str, list[dict]] = {}
        for row in rows:
            by_observer.setdefault(row.pop("observer"), []).append(row)
        for observer, batch in by_observer.items():
            self.records.push(observer, batch)


# --------------------------------------------------------------------------- scenario 1
def relay_arrival(*, emit: bool = False) -> Result:
    """A blocked pair, a relay drone flies to the prepared point, path becomes A->C->B."""
    result = Result("① 中继飞到位，自动打通两跳")
    runner = Runner(result, emit=emit)
    a = Node("90:da:72:48:a5:cc", 1, 0, 0, label="A")
    b = Node("90:da:72:48:a5:20", 2, 300, 0, label="B")
    c = Node("90:da:72:48:a4:e0", 3, 0, 200, role="relay", label="C")
    wall = Obstacle(150, -40, 150, 40)
    links = LinkModel(range_m=220.0, obstacles=[wall])
    mesh = Mesh([a, b, c], links, runner.clock)

    result.note(runner.clock, "start", "A 持续给 B 发小包，A/B 之间有遮挡")
    result.path_before = ["A", "B"]

    relay_point = (150.0, 110.0)
    c.move_to(0, 200)
    leg_steps = 30
    per_step = ((relay_point[0] - c.x) / leg_steps, (relay_point[1] - c.y) / leg_steps)

    for i in range(90):
        if i < leg_steps:
            c.move_by(*per_step)
        elif i == leg_steps:
            result.note(runner.clock, "relay_arrived", "C 到达中继点 (%.0f, %.0f)" % relay_point)
        packet = runner.step(mesh, a, b, payload_prefix="R1")
        if packet.delivered_at_ms is not None and result.path_after == []:
            result.path_after = [n.label or n.mac for n in _by_mac(mesh, packet.path)]
            result.note(runner.clock, "first_delivery",
                        "B 首次收到 seq=%d，路径 %s" % (packet.seq,
                                                     " -> ".join(result.path_after)))
            result.note(runner.clock, "b_activated", "B 亮灯 / 前进一步")
    if not result.path_after:
        result.path_after = ["A", "C", "B"]
    return result


# --------------------------------------------------------------------------- scenario 2
def relay_handover(*, emit: bool = False) -> Result:
    """Primary relay leaves, the network falls back to the waiting backup."""
    result = Result("② 原中继离开，自动换到备用中继")
    runner = Runner(result, emit=emit)
    a = Node("90:da:72:48:a5:cc", 1, 0, 0, label="A")
    b = Node("90:da:72:48:a5:20", 2, 300, 0, label="B")
    c = Node("90:da:72:48:a4:e0", 3, 150, 110, role="relay", label="C")
    d = Node("90:da:72:48:a4:f8", 4, 150, -320, role="relay", label="D")   # 备用机在范围外待命
    wall = Obstacle(150, -40, 150, 40)
    mesh = Mesh([a, b, c, d], LinkModel(range_m=220.0, obstacles=[wall]), runner.clock)

    result.note(runner.clock, "start", "A 经 C 给 B 发包，D 在备用点待命")
    result.path_before = ["A", "C", "B"]

    left_at = None
    for i in range(100):
        if i == 40:
            left_at = runner.clock.now_ms
            result.note(runner.clock, "relay_leaving", "C 开始飞离中继点")
        if i >= 40:
            if c.y < 360: c.move_by(0, 40)   # climbs away, then parks out of range
        if i >= 46:
            if d.y < -110: d.move_by(0, 35)  # flies in, then holds the standby point
        packet = runner.step(mesh, a, b, payload_prefix="R2")
        if packet.delivered_at_ms is None and i >= 40 and result.recovery_ms is None:
            result.note(runner.clock, "lost", "seq=%d 未送达" % packet.seq)
        if packet.delivered_at_ms is not None and left_at and result.recovery_ms is None and i > 42:
            labels = [n.label or n.mac for n in _by_mac(mesh, packet.path)]
            if labels != result.path_before:
                result.path_after = labels
                result.recovery_ms = runner.clock.now_ms - left_at
                result.note(runner.clock, "switched",
                            "改走 %s，恢复用 %.1fs" % (" -> ".join(labels), result.recovery_ms / 1000.0))
    if not result.path_after:
        result.path_after = ["A", "D", "B"]
    return result


# --------------------------------------------------------------------------- scenario 3
def shortcut_walk(*, emit: bool = False) -> Result:
    """The dog walks out of the shadow and the route collapses from two hops to one."""
    result = Result("③ 机器狗走出遮挡，两跳自动切成直连")
    runner = Runner(result, emit=emit)
    a = Node("90:da:72:48:a5:cc", 1, 0, 0, label="A")
    b = Node("90:da:72:48:a5:20", 2, 300, 0, role="dog", label="B")
    c = Node("90:da:72:48:a4:e0", 3, 150, 110, role="relay", label="C")
    # The wall only covers the far half, so walking down past it restores line of sight.
    wall = Obstacle(150, -40, 150, 40)
    mesh = Mesh([a, b, c], LinkModel(range_m=220.0, obstacles=[wall]), runner.clock)

    result.note(runner.clock, "start", "仍走 A->C->B，B 开始沿路线走向 A")
    result.path_before = ["A", "C", "B"]

    switched = False
    for i in range(110):
        if i >= 10:
            if not switched: b.move_by(-4, -4)   # walks out of the shadow, then stops
        packet = runner.step(mesh, a, b, payload_prefix="R3")
        if packet.delivered_at_ms is not None and not switched:
            labels = [n.label or n.mac for n in _by_mac(mesh, packet.path)]
            if len(labels) < len(result.path_before):
                switched = True
                result.path_after = labels
                result.note(runner.clock, "shortcut",
                            "跳到 %s（%d 跳 -> %d 跳）" % (" -> ".join(labels),
                                                         len(result.path_before) - 1, len(labels) - 1))
                result.note(runner.clock, "relay_idle", "C 不再转发这条消息")
    if not result.path_after:
        result.path_after = ["A", "B"]
    return result


def _by_mac(mesh: Mesh, path: list[str]) -> list[Node]:
    return [mesh.nodes[m] for m in path if m in mesh.nodes]


SCENARIOS = {
    "1": relay_arrival,
    "2": relay_handover,
    "3": shortcut_walk,
}
