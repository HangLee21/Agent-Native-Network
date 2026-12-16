"""A small polling hook for the existing UART-owning reader on Linux."""
import json
import errno
try:
    import fcntl
except ImportError:  # Importable for host-side tests; the reader runs on Linux.
    fcntl = None
import os
import socket
import stat

from tailnet_control_core import Controller

LIMIT = 16384


class ControlServer:
    def __init__(self, path, db_path):
        if fcntl is None:
            raise RuntimeError('Linux flock is required')
        self.path = path
        self.link = self.writer = None
        self.lockfile = open(path + '.lock', 'a+')
        fcntl.flock(self.lockfile.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            previous = os.lstat(path)
        except FileNotFoundError:
            previous = None
        if previous is not None:
            if not stat.S_ISSOCK(previous.st_mode):
                raise RuntimeError('control socket path is not a socket')
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
                probe.settimeout(1)
                try:
                    probe.connect(path)
                except OSError as exc:
                    if exc.errno != errno.ECONNREFUSED:
                        raise
                else:
                    raise RuntimeError('control socket already in use')
            current = os.lstat(path)
            if (current.st_dev, current.st_ino) != (previous.st_dev, previous.st_ino):
                raise RuntimeError('control socket changed during inspection')
            os.unlink(path)
        self.listener.bind(path)
        self.bound = os.lstat(path)
        os.chmod(path, 0o600)
        self.listener.listen(8)
        self.listener.setblocking(False)
        self.controller = Controller(db_path, self.exchange)

    def exchange(self, command):
        return self.link.ask(command, timeout=3.0)

    def poll(self, link, writer):
        self.link, self.writer = link, writer
        self.controller.recover_due()
        try:
            conn, _ = self.listener.accept()
        except BlockingIOError:
            return
        with conn:
            conn.settimeout(1.0)
            try:
                wire = b''
                while b'\n' not in wire and len(wire) <= LIMIT:
                    part = conn.recv(4096)
                    if not part:
                        break
                    wire += part
                if len(wire) > LIMIT or b'\n' not in wire:
                    raise ValueError('invalid_request')
                request = json.loads(wire.split(b'\n', 1)[0])
                self.link, self.writer = link, writer
                result = self.controller.handle(request)
            except (OSError, ValueError, UnicodeDecodeError):
                result = {'ok': False, 'reply': None, 'error': 'invalid_request_or_reader_io'}
            try:
                conn.sendall(json.dumps(result, separators=(',', ':')).encode() + b'\n')
            except OSError:
                pass

    def close(self):
        self.listener.close()
        try:
            current = os.lstat(self.path)
            if (current.st_dev, current.st_ino) == (self.bound.st_dev, self.bound.st_ino):
                os.unlink(self.path)
        except FileNotFoundError:
            pass
        self.lockfile.close()
