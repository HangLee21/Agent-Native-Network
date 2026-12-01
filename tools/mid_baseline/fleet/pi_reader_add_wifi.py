"""Add periodic WiFi-neighbour reporting to node_reader, indentation-agnostic."""
import pathlib
import py_compile
import sys

P = pathlib.Path("/home/eora/eora/node_reader.py")
lines = P.read_text(encoding="utf-8").splitlines()

if any("wifi_peers" in ln for ln in lines):
    print("already patched")
    sys.exit(0)

HELPER = '''
# --- host WiFi mesh reporting -------------------------------------------------
# The firmware drops a host-reported neighbour after about 12 s, while an LRN1
# uplink only leaves every 10 s. A one-shot report therefore never survives to
# the next frame, which is why the WiFi link kept vanishing from the gateway.
WIFI_REPORT_S = 3.0
WIFI_IFACE = "wlan1"
IW = "/usr/sbin/iw"


def wifi_peers():
    """Live neighbours of the USB adapter, shaped as firmware neighbour rows."""
    import re as _re
    import subprocess as _sp
    try:
        out = _sp.run([IW, "dev", WIFI_IFACE, "station", "dump"],
                      capture_output=True, text=True, timeout=5).stdout
    except (OSError, _sp.TimeoutExpired):
        return None
    rows, cur = [], None
    for line in out.splitlines():
        s = line.strip()
        m = _re.match(r"^Station ([0-9a-fA-F:]{17})", s)
        if m:
            cur = {"mac": m.group(1).lower(), "rssi": None}
            rows.append(cur)
            continue
        if cur is None:
            continue
        m = _re.search(r"signal:\\s*(-?\\d+)", s)
        if m:
            cur["rssi"] = int(m.group(1))
    return [r for r in rows if r["mac"]]
'''

anchor = next(i for i, ln in enumerate(lines) if ln.startswith("def open_node("))
lines[anchor:anchor] = HELPER.splitlines()
print("helper inserted before line", anchor + 1)

# main loop: find "while True:" that follows "def main("
main_at = next(i for i, ln in enumerate(lines) if ln.startswith("def main("))
loop_at = next(i for i in range(main_at, len(lines)) if lines[i].strip() == "while True:")
ind = " " * (len(lines[loop_at]) - len(lines[loop_at].lstrip()))
lines[loop_at:loop_at] = [ind + "last_wifi = 0.0"]
print("last_wifi inserted before line", loop_at + 1)

# read anchor
read_at = next(i for i, ln in enumerate(lines) if "link.read(8192)" in ln)
ind2 = " " * (len(lines[read_at]) - len(lines[read_at].lstrip()))
# the next line is `now = time.monotonic()`
now_at = read_at + 1
assert "time.monotonic()" in lines[now_at], lines[now_at]
block = [
    ind2 + "if now - last_wifi >= WIFI_REPORT_S:",
    ind2 + "    last_wifi = now",
    ind2 + "    try:",
    ind2 + "        peers = wifi_peers()",
    ind2 + "        if peers is not None:",
    ind2 + "            link.write((json.dumps({'cmd': 'neighbor_report', 'src': 1,",
    ind2 + "                                    'nonce': 'wifi-' + secrets.token_hex(3),",
    ind2 + "                                    'peers': peers}) + '\\n').encode())",
    ind2 + "    except OSError:",
    ind2 + "        pass",
]
lines[now_at + 1:now_at + 1] = block
print("report block inserted after line", now_at + 1)

P.write_text("\n".join(lines) + "\n", encoding="utf-8")
py_compile.compile(str(P), doraise=True)
print("patched and compiles")
