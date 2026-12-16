"""One UART byte stream and event dispatcher for reader and management requests."""
import json
import secrets
import time

# Outbound field_records can contain eight 160-byte payloads plus metadata;
# the input-side SERIAL_MAX=1024 is not an output limit. 64 KiB leaves ample
# headroom for field_records and the firmware's bounded neighbour/route lists.
MAX_SERIAL_LINE_BYTES = 65536

class SerialPump:
    def __init__(self, link, dispatch, on_reply=None):
        self.link = link
        self.dispatch = dispatch
        self.on_reply = on_reply
        self.wait_command = None
        self.buffer = bytearray()
        self.discarding_oversize = False
        self.oversize_lines = 0
        self.wait_nonce = self.wait_cmd = None
        self.reply = None
        self.last_rx = time.monotonic()

    def write(self, data):
        return self.link.write(data)

    def close(self):
        return self.link.close()

    def read_once(self):
        chunk = self.link.read(8192)
        if not chunk:
            return False
        self.last_rx = time.monotonic()
        offset = 0
        while offset < len(chunk):
            newline = chunk.find(b'\n', offset)
            end = len(chunk) if newline < 0 else newline
            if self.discarding_oversize:
                if newline < 0:
                    break
                self.discarding_oversize = False
                offset = newline + 1
                continue
            if len(self.buffer) + end - offset > MAX_SERIAL_LINE_BYTES:
                self.buffer.clear()
                self.oversize_lines += 1
                self.discarding_oversize = newline < 0
                self.dispatch({'event': 'serial_line_oversize', 'limit_bytes': MAX_SERIAL_LINE_BYTES,
                               'total': self.oversize_lines})
                if newline < 0:
                    break
                offset = newline + 1
                continue
            self.buffer.extend(chunk[offset:end])
            if newline < 0:
                break
            raw = bytes(self.buffer)
            self.buffer.clear()
            offset = newline + 1
            try:
                event = json.loads(raw.strip())
            except (ValueError, UnicodeDecodeError):
                continue  # same invalid-JSON policy as the reader
            if not isinstance(event, dict):
                continue
            # Every complete event, including matching replies, traverses the
            # original reader's dispatch exactly once, in arrival order.
            self.dispatch(event)
            if (self.wait_nonce is not None and self.reply is None
                    and event.get('nonce') == self.wait_nonce
                    and event.get('cmd') == self.wait_cmd):
                self.reply = event
                if self.on_reply is not None:
                    try:
                        self.on_reply(self.wait_command, event)
                    except Exception:
                        self.dispatch({'event': 'reader_cache_error'})
        return True

    def ask(self, command, timeout=3.0):
        if self.wait_nonce is not None:
            raise RuntimeError('nested serial request')
        nonce = 'tc-' + secrets.token_hex(8)
        self.wait_nonce, self.wait_cmd, self.reply = nonce, command['cmd'], None
        self.wait_command = command.copy()
        try:
            wire = dict(command, nonce=nonce)
            self.write((json.dumps(wire, separators=(',', ':')) + '\n').encode())
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline and self.reply is None:
                self.read_once()
            return self.reply
        finally:
            self.wait_nonce = self.wait_cmd = self.reply = self.wait_command = None
