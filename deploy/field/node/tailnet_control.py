#!/usr/bin/env python3
"""Fixed SSH entry point; the existing serial reader owns the board."""
import json
import os
import socket
import sys
from tailnet_control_cache import read_cache
from rx_journal_find import read_rx_journal

SOCKET = os.path.expanduser('~/eora/tailnet-control.sock')
CACHE = os.path.expanduser('~/eora/tailnet-records.sqlite3')
LIMIT = 16384


def main():
    try:
        raw = sys.stdin.buffer.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise ValueError('request_too_large')
        request = json.loads(raw)
        if not isinstance(request, dict):
            raise ValueError('invalid_request')
        if request.get('cmd') in ('cached_records', 'cached_find'):
            print(json.dumps(read_cache(CACHE, request), separators=(',', ':')))
            return 0
        if request.get('cmd') == 'rx_journal_find':
            print(json.dumps(read_rx_journal(request), separators=(',', ':')))
            return 0
        wire = json.dumps(request, separators=(',', ':')).encode() + b'\n'
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(15)
            conn.connect(SOCKET)
            conn.sendall(wire)
            response = b''
            while b'\n' not in response and len(response) <= LIMIT:
                part = conn.recv(4096)
                if not part:
                    break
                response += part
        if len(response) > LIMIT or b'\n' not in response:
            raise ValueError('invalid_reader_response')
        result = json.loads(response.split(b'\n', 1)[0])
        if not isinstance(result, dict):
            raise ValueError('invalid_reader_response')
    except (OSError, ValueError, json.JSONDecodeError):
        result = {'ok': False, 'reply': None, 'error': 'reader_unavailable_or_response_unknown'}
    print(json.dumps(result, separators=(',', ':')))
    return 0


if __name__ == '__main__':
    sys.exit(main())
