"""Emit a corrected local JSONL copy using the same transformation as sync."""
import argparse
import os
from pathlib import Path
import tempfile

import ann_clock


def export(source, anchors, out):
    if out.name.startswith('observations-') and out.suffix == '.jsonl':
        raise ValueError('output must not be a sync input')
    if out.exists():
        raise FileExistsError(out)
    fd, temp = tempfile.mkstemp(dir=out.parent, prefix='.export-')
    count = 0
    try:
        with os.fdopen(fd, 'wb') as dest, source.open('rb') as incoming:
            for line in incoming:
                if not line.endswith(b'\n'):
                    raise ValueError('incomplete input line')
                dest.write(ann_clock.for_archive(line, anchors))
                count += 1
            dest.flush()
            os.fsync(dest.fileno())
        os.link(temp, out)  # Exclusive publish, even if another export ran concurrently.
        return count
    finally:
        Path(temp).unlink(missing_ok=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--anchors', type=Path, default=Path('/var/lib/ann-clock'))
    args = parser.parse_args()
    print('exported', export(args.source, args.anchors, args.output))
