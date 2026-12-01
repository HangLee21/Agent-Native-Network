"""按脚本"指定链路"的演示器：链路由人写死，定时器负责推进。

与 core.py 的物理模型不同，这里不做距离/遮挡计算，也不做路由发现 ——
链路表就是唯一事实来源：

    {
      "nodes":   [{"id": "A", "mac": "...", "number": 1}, ...],
      "links":   [["A", "B", false], ["A", "C", true]],      // 第三项 = 是否连通
      "timeline":[
        {"at_s": 0,  "links": [["A","B",false]], "traffic": {"from":"A","to":"B"}},
        {"at_s": 20, "links": [["A","C",true],["C","B",true]]}
      ]
    }

每一拍把它渲染成一帧 LRN1 交给真实网关，路径由声明出来的图直接查出来，
所以屏幕上看到的连线就是脚本里写的那几条。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from .core import Clock, Lrn1Emitter, Node, RecordEmitter, Packet, encode_lrn1, record_for


@dataclass
class Declared:
    """声明的连通图：节点 + 邻接表，没有物理模型。"""

    nodes: dict[str, Node]
    neighbours: dict[str, dict[str, float]] = field(default_factory=dict)

    @classmethod
    def build(cls, node_specs: list[dict], links: list[list]) -> "Declared":
        nodes = {}
        for spec in node_specs:
            node = Node(
                mac=spec["mac"], number=int(spec.get("number", 0)),
                x=float(spec.get("x", 0)), y=float(spec.get("y", 0)),
                boot=int(spec.get("boot", 1)), role=spec.get("role", "node"),
                label=spec.get("id") or spec["mac"][-5:],
            )
            nodes[spec["id"]] = node
        declared = cls(nodes={n.mac: n for n in nodes.values()}, neighbours={m: {} for m in nodes})
        declared.apply(links)
        return declared

    def apply(self, links: list[list]) -> None:
        by_label = {n.label: mac for mac, n in self.nodes.items()}
        table = {m: {} for m in self.nodes}
        for entry in links:
            a, b, up = entry[0], entry[1], bool(entry[2]) if len(entry) > 2 else True
            rssi = float(entry[3]) if len(entry) > 3 else -55.0
            direction = entry[4] if len(entry) > 4 else "<>"
            ma, mb = by_label.get(a), by_label.get(b)
            if not ma or not mb or not up:
                continue
            if direction in ("<>", "a>b", "both"):
                table[ma][mb] = rssi
            if direction in ("<>", "b>a", "both"):
                table[mb][ma] = rssi
        self.neighbours = table

    def path(self, src_label: str, dst_label: str) -> list[str] | None:
        by_label = {n.label: mac for mac, n in self.nodes.items()}
        src, dst = by_label.get(src_label), by_label.get(dst_label)
        if not src or not dst:
            return None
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
            return None
        out, cur = [], dst
        while cur is not None:
            out.append(cur)
            cur = prev[cur]
        return list(reversed(out))


@dataclass
class Script:
    name: str
    tick_ms: int
    nodes: list[dict]
    timeline: list[dict]

    @classmethod
    def load(cls, path: Path) -> "Script":
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or "nodes" not in raw or "timeline" not in raw:
            raise ValueError("脚本需要 nodes 与 timeline 两个字段")
        timeline = sorted(raw["timeline"], key=lambda s: float(s.get("at_s", 0)))
        return cls(name=raw.get("name") or path.stem,
                   tick_ms=int(raw.get("tick_ms", 1000)),
                   nodes=raw["nodes"], timeline=timeline)


class Player:
    """定时器推进时间线，把每一拍的链路渲染成 LRN1。"""

    def __init__(self, script: Script, *, emit: bool, realtime: bool = False):
        self.script = script
        self.emit = emit
        self.realtime = realtime
        self.clock = Clock()
        self.lrn1 = Lrn1Emitter() if emit else None
        self.records = RecordEmitter() if emit else None
        self.events: list[tuple[int, str]] = []
        self.sent = 0
        self.delivered = 0
        self.lost = 0
        self.seq = 0
        self.flow_paths: dict[tuple[str, str], dict] = {}

        self.first_delivery_ms: int | None = None

    # -- timeline ----------------------------------------------------------
    def _apply_due(self, declared: Declared, index: int) -> int:
        """Apply every timeline entry whose at_s has been reached."""
        while index < len(self.script.timeline):
            step = self.script.timeline[index]
            if float(step.get("at_s", 0)) * 1000 > self.clock.now_ms:
                break
            if "links" in step:
                declared.apply(step["links"])
                self.events.append((self.clock.now_ms, "links: " + _describe(step["links"])))
            if "path" in step:
                self.events.append((self.clock.now_ms, "path forced: " + " -> ".join(step["path"])))
            index += 1
        return index

    def run(self) -> dict:
        declared = Declared.build(self.script.nodes, [])
        index = 0
        duration_ms = int(float(self.script.timeline[-1].get("at_s", 0)) * 1000) + 30_000
        traffic = [{"from": "A", "to": "B"}]
        while self.clock.now_ms <= duration_ms:
            index = self._apply_due(declared, index)
            step_now = _active_step(self.script.timeline, self.clock.now_ms)
            if step_now and "traffic" in step_now:
                traffic = step_now["traffic"]
            self._tick(declared, traffic)
            self.clock.advance(self.script.tick_ms)
            if self.realtime:
                import time

                time.sleep(self.script.tick_ms / 1000.0)
        return self.report()

    def _tick(self, declared: Declared, traffic: dict) -> None:
        if self.lrn1:
            for node in declared.nodes.values():
                self.lrn1.push(encode_lrn1(node, declared, self.clock.now_ms, self.seq, with_status=True, with_gps=True))
        flows = traffic if isinstance(traffic, list) else [traffic]
        for flow in flows:
            src, dst = flow.get("from", "A"), flow.get("to", "B")
            path = declared.path(src, dst)
            self.seq += 1
            self.sent += 1
            labels = [declared.nodes[m].label for m in path] if path else []
            if path:
                self.delivered += 1
                if self.first_delivery_ms is None:
                    self.first_delivery_ms = self.clock.now_ms
                entry = self.flow_paths.setdefault((src, dst), {"from": src, "to": dst, "before": labels})
                if labels != entry["before"]:
                    entry["after"] = labels
                self._push(declared, path, src, dst, delivered=True)
            else:
                self.lost += 1
                self._push(declared, [], src, dst, delivered=False)

    def _push(self, declared: Declared, path: list[str], src: str, dst: str, *, delivered: bool) -> None:
        if not self.records:
            return
        packet = Packet(origin=_mac_of(declared, src), dst=_mac_of(declared, dst), seq=self.seq,
                        payload=("P#%04d" % self.seq).encode(), sent_at_ms=self.clock.now_ms)
        rows = [record_for(packet, "source_admitted", packet.origin, self.clock.now_ms, 0),
                record_for(packet, "source_submitted", packet.origin, self.clock.now_ms, 0)]
        for hop, mac in enumerate(path[1:-1], start=1):
            rows.append(record_for(packet, "relay_received", mac, self.clock.now_ms, hop))
            rows.append(record_for(packet, "relay_submitted", mac, self.clock.now_ms, hop))
        if delivered and path:
            rows.append(record_for(packet, "destination_received", path[-1], self.clock.now_ms, len(path) - 1))
        by_observer: dict[str, list[dict]] = {}
        for row in rows:
            by_observer.setdefault(row.pop("observer"), []).append(row)
        for observer, batch in by_observer.items():
            self.records.push(observer, batch)

    def report(self) -> dict:
        return {
            "name": self.script.name,
            "sent": self.sent, "delivered": self.delivered, "lost": self.lost,
            "first_delivery_ms": self.first_delivery_ms,
            "flows": [
                {"from": e["from"], "to": e["to"],
                 "before": e["before"], "after": e.get("after")}
                for e in self.flow_paths.values()
            ],
            "events": [{"at_ms": at, "detail": text} for at, text in self.events],
        }


def _active_step(timeline: list[dict], now_ms: int) -> dict | None:
    active = None
    for step in timeline:
        if float(step.get("at_s", 0)) * 1000 <= now_ms:
            active = step
        else:
            break
    return active


def _describe(links: list[list]) -> str:
    parts = []
    for entry in links:
        up = bool(entry[2]) if len(entry) > 2 else True
        parts.append("%s-%s %s" % (entry[0], entry[1], "通" if up else "断"))
    return ", ".join(parts)


def _mac_of(declared: Declared, label: str) -> str:
    for mac, node in declared.nodes.items():
        if node.label == label:
            return mac
    return label
