"""Read wlan1 IBSS peers with iw and report them to EORA as neighbour_report.

Runs on the Pi. Uses the project's own pi_node_probe so the serial port and baud
match whatever node_reader uses; the caller stops node_reader first.
"""
import json
import re
import subprocess
import sys

IW = "/usr/sbin/iw"
IFACE = "wlan1"

STATION = re.compile(r"^Station ([0-9a-fA-F:]{17})")
SIGNAL = re.compile(r"signal:\s*(-?\d+)")
INACTIVE = re.compile(r"inactive time:\s*(\d+)")


def peers():
    try:
        out = subprocess.run([IW, "dev", IFACE, "station", "dump"],
                             capture_output=True, text=True, timeout=8).stdout
    except (OSError, subprocess.TimeoutExpired) as exc:
        print("iw failed: %s" % exc, file=sys.stderr)
        return []
    found, current = [], None
    for line in out.splitlines():
        line = line.strip()
        m = STATION.match(line)
        if m:
            current = {"mac": m.group(1).lower(), "rssi": None, "inactive_ms": None}
            found.append(current)
            continue
        if current is None:
            continue
        m = SIGNAL.search(line)
        if m:
            current["rssi"] = int(m.group(1))
        m = INACTIVE.search(line)
        if m:
            current["inactive_ms"] = int(m.group(1))
    # A station silent for more than a few seconds is not a live link.
    return [p for p in found if (p["inactive_ms"] or 0) < 5000]


def main():
    rows = peers()
    print("wlan1 邻居: %s" % json.dumps(rows, ensure_ascii=False))
    from pi_node_probe import Node, candidate_ports
    ports = candidate_ports()
    if not ports:
        print("没有串口", file=sys.stderr)
        return 1
    node = Node(ports[0])
    try:
        reply = node.ask("neighbor_report", timeout=8, extra={"src": 1, "peers": rows})
    finally:
        node.close()
    print("EORA 回复: %s" % json.dumps(reply, ensure_ascii=False)[:400])
    return 0


if __name__ == "__main__":
    sys.exit(main())
