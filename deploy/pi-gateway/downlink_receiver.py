#!/usr/bin/env python3
"""Explicit opt-in LoRa receiver with downlink; replaces, never shares, UDP owner."""
import argparse
import sys
import topology_server


def port(value):
    value = int(value)
    if not 1024 <= value <= 65535: raise argparse.ArgumentTypeError('invalid port')
    return value


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--udp-port', required=True, type=port)
    p.add_argument('--http-port', required=True, type=port)
    p.add_argument('--tx-config', required=True, help='explicit configured frequency and RF chain JSON')
    args = p.parse_args()
    sys.argv = [sys.argv[0], '--udp-port', str(args.udp_port), '--port', str(args.http_port), '--tx-config', args.tx_config]
    topology_server.main()


if __name__ == '__main__': main()
