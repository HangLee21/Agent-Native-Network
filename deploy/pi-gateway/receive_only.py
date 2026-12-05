#!/usr/bin/env python3
"""Explicitly started receive-only adapter for the frozen topology receiver."""
import argparse
import signal
import threading
from http.server import ThreadingHTTPServer

import topology_server as receiver


def port(value):
    value = int(value)
    if not 1024 <= value <= 65535:
        raise argparse.ArgumentTypeError('port must be in 1024..65535')
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--udp-port', required=True, type=port)
    parser.add_argument('--http-port', required=True, type=port)
    args = parser.parse_args()
    topology = receiver.Topology()
    base = receiver.handler_for(topology)

    class ReceiveOnly(base):
        def do_GET(self):
            if self.path.split('?')[0] not in ('/', '/api/v1/lora/topology'):
                self.send_error(404)
                return
            super().do_GET()

        def do_POST(self):
            self.send_error(405, 'receive-only')

    server = ThreadingHTTPServer(('127.0.0.1', args.http_port), ReceiveOnly)
    stop = threading.Event()
    worker = threading.Thread(target=receiver.supervise_udp,
                              args=(topology, args.udp_port, stop), daemon=True)
    worker.start()

    def shutdown(_signum, _frame):
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    print('HTTP listening on loopback; inspect receiver.worker_state for UDP readiness', flush=True)
    try:
        server.serve_forever(poll_interval=0.2)
    finally:
        stop.set()
        server.server_close()
        worker.join(4)


if __name__ == '__main__':
    main()
