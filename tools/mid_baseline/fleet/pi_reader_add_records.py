"""Push board packet records to the PC over the management channel (Tailscale)."""
import pathlib
import py_compile
import sys

P = pathlib.Path("/home/eora/eora/node_reader.py")
lines = P.read_text(encoding="utf-8").splitlines()

if any("push_records" in ln for ln in lines):
    print("already patched")
    sys.exit(0)

HELPER = '''
# --- packet-record push (management channel) ---------------------------------
# The board already keeps a small RAM ring of business packet records. LoRa cannot
# carry the payload, so the full records travel over the Pi's own network strictly
# as an out-of-band audit channel; the radio path stays the only in-band evidence.
RECORD_POLL_S = 5.0
RECORD_URL = os.environ.get("EORA_RECORD_URL", "")


def _ask(link, payload, timeout=3.0):
    nonce = "rec-" + secrets.token_hex(3)
    body = dict(payload)
    body["nonce"] = nonce
    link.write((json.dumps(body) + "\\n").encode())
    deadline = time.monotonic() + timeout
    buf = bytearray()
    while time.monotonic() < deadline:
        chunk = link.read(4096)
        if not chunk:
            continue
        buf.extend(chunk)
        while b"\\n" in buf:
            raw, _, rest = buf.partition(b"\\n")
            buf[:] = rest
            try:
                reply = json.loads(raw)
            except ValueError:
                continue
            if isinstance(reply, dict) and reply.get("nonce") == nonce:
                return reply
    return None


def push_records(link, node_id, state):
    """Send the board's new packet records to the PC; never blocks the log loop long."""
    if not RECORD_URL or not node_id:
        return
    reply = _ask(link, {"cmd": "field_records", "after": state.get("cursor", 0)}, 3.0)
    if not isinstance(reply, dict) or reply.get("ok") is not True:
        return
    records = reply.get("records") or []
    if not records:
        return
    try:
        state["cursor"] = max(int(r.get("cursor") or 0) for r in records)
    except (TypeError, ValueError):
        return
    body = json.dumps({"observer": node_id, "records": records}).encode("utf-8")
    request = urllib.request.Request(RECORD_URL, data=body, method="POST",
                                     headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(request, timeout=5).read()
    except OSError:
        pass
'''

anchor = next(i for i, ln in enumerate(lines) if ln.startswith("def open_node("))
lines[anchor:anchor] = HELPER.splitlines()

if "import urllib.request" not in "\n".join(lines):
    top = next(i for i, ln in enumerate(lines) if ln.startswith("import "))
    lines.insert(top, "import urllib.request")

main_at = next(i for i, ln in enumerate(lines) if ln.startswith("def main("))
loop_at = next(i for i in range(main_at, len(lines)) if lines[i].strip() == "while True:")
ind = " " * (len(lines[loop_at]) - len(lines[loop_at].lstrip()))
lines[loop_at:loop_at] = [ind + "last_records = 0.0", ind + "record_state = {}",
                          ind + "current_node = None"]

info_at = next(i for i, ln in enumerate(lines) if 'request(link, "info")' in ln)
ind_info = " " * (len(lines[info_at]) - len(lines[info_at].lstrip()))
lines.insert(info_at + 1, ind_info + 'current_node = info.get("node_id")')

read_at = next(i for i, ln in enumerate(lines) if "link.read(8192)" in ln)
now_at = read_at + 1
assert "time.monotonic()" in lines[now_at], lines[now_at]
ind2 = " " * (len(lines[now_at]) - len(lines[now_at].lstrip()))
block = [
    ind2 + "if now - last_records >= RECORD_POLL_S:",
    ind2 + "    last_records = now",
    ind2 + "    try:",
    ind2 + "        push_records(link, current_node, record_state)",
    ind2 + "    except OSError:",
    ind2 + "        pass",
]
lines[now_at + 1:now_at + 1] = block

P.write_text("\n".join(lines) + "\n", encoding="utf-8")
py_compile.compile(str(P), doraise=True)
print("patched and compiles")
