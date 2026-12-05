"""Launch the local Studio with persistent data outside the source checkout."""
import argparse
import os
from pathlib import Path
import sys
import time
import uuid


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    default_root = (Path(os.environ['LOCALAPPDATA']) / 'NetworkStudio' if os.environ.get('LOCALAPPDATA')
                    else Path.home() / '.local' / 'state' / 'network-studio')
    parser.add_argument('--state-dir', type=Path, default=default_root)
    parser.add_argument('--fleet', type=Path)
    args, rest = parser.parse_known_args(argv)
    # Managed paths must not be overwritten by pass-through switches.
    managed = ('--output', '--fleet', '--packets-db', '--replay-db', '--inject-config')
    if any(x == key or x.startswith(key+'=') for x in rest for key in managed):
        parser.error('configure managed paths with --state-dir or --fleet')
    root = Path(__file__).resolve().parents[2]
    state = args.state_dir.expanduser().resolve()
    state.mkdir(parents=True, exist_ok=True)
    output = state / 'runs' / (time.strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:8])
    output.parent.mkdir(parents=True, exist_ok=True)
    fleet = args.fleet.expanduser().resolve() if args.fleet else root / 'tools/network_studio/fleet.empty.json'
    from . import studio
    saved = sys.argv
    sys.argv = ['network-studio', '--output', str(output), '--fleet', str(fleet),
                '--packets-db', str(state / 'packets.sqlite3'), '--replay-db', str(state / 'replay.sqlite3'),
                '--inject-config', str(state / 'inject.json'), *rest]
    try:
        return studio.main()
    finally:
        sys.argv = saved


if __name__ == '__main__':
    main()
