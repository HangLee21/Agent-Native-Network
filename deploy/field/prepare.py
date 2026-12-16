"""Render an offline field upgrade into a new private directory. No SSH, UART or service changes."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil

ROOT = Path(__file__).resolve().parent
CHANNELS = (470000, 470200, 470400, 470600, 471100, 471300, 471500, 471700)


def validate(cfg):
    if set(cfg) != {'nodes', 'node', 'sysid', 'rover', 'archive_host', 'eui'}:
        raise ValueError('invalid configuration keys')
    for key in ('node', 'sysid'):
        if type(cfg[key]) != int or not 1 <= cfg[key] <= 255:
            raise ValueError(key)
    if not re.fullmatch(r'rover[0-9]{2,3}', cfg['rover']):
        raise ValueError('rover')
    if not re.fullmatch(r'[0-9a-f]{16}', cfg['eui']) or not int(cfg['eui'], 16):
        raise ValueError('gateway EUI')
    host = cfg['archive_host']
    if len(host) > 253 or not all(re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?', part)
                                  for part in host.split('.')):
        raise ValueError('archive host')
    nodes = {}
    seen = set()
    for row in cfg['nodes']:
        if set(row) != {'node', 'mac', 'khz'}:
            raise ValueError('invalid row')
        n, m, k = row['node'], row['mac'], row['khz']
        if type(n) != int or not 1 <= n <= 255 or n in nodes:
            raise ValueError('invalid or duplicate node')
        if (not re.fullmatch(r'(?:[0-9a-f]{2}:){5}[0-9a-f]{2}', m)
                or not int(m.replace(':', ''), 16) or int(m[:2], 16) & 1 or m in seen):
            raise ValueError('invalid or duplicate MAC')
        if type(k) != int or k not in CHANNELS:
            raise ValueError('unexpected channel')
        nodes[n] = (m, k)
        seen.add(m)
    if cfg['node'] not in nodes:
        raise ValueError('selected node is not in the channel plan')
    return nodes


def verify():
    manifest = json.loads((ROOT/'release.json').read_bytes())
    for name, digest in manifest['files'].items():
        path = ROOT/name
        if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError('release mismatch: ' + name)
    return manifest


def render(cfg, dest):
    nodes = validate(cfg)
    manifest = verify()
    dest = dest.resolve()
    if dest.is_relative_to(ROOT) or any((d/'.git').exists() for d in (dest, *dest.parents)):
        raise ValueError('use a private output directory outside version control')
    mac, khz = nodes[cfg['node']]
    plan = '\n'.join(f"    ({n}, '{m}'): {freq/1000:.1f}," for n, (m, freq) in sorted(nodes.items()))
    values = dict(PLAN=plan, NODE=str(cfg['node']), MAC=mac, ROVER=cfg['rover'],
                  SYSID=str(cfg['sysid']), EUI=cfg['eui'], ARCHIVE_HOST=cfg['archive_host'])
    dest.mkdir(mode=0o700)
    for name in manifest['files']:
        if name.split('/')[0] not in ('node', 'gateway', 'units', 'control'):
            continue
        target = dest/name.removesuffix('.in')
        target.parent.mkdir(parents=True, exist_ok=True)
        if name.endswith('.in'):
            text = (ROOT/name).read_text(encoding='utf-8')
            for key, value in values.items():
                text = text.replace('@'+key+'@', value)
            if re.search(r'@[A-Z_]+@', text):
                raise ValueError('unresolved placeholder in ' + name)
            target.write_bytes(text.encode())
        else:
            shutil.copyfile(ROOT/name, target)
    (dest/'radio.json').write_text(json.dumps(dict(cmd='lora_ref_config', frequency_hz=khz*1000,
                                                    jitter_ms=1000))+'\n', encoding='ascii')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('config', type=Path)
    p.add_argument('output', type=Path)
    args = p.parse_args()
    os.umask(0o077)
    render(json.loads(args.config.read_bytes()), args.output)
    print('Prepared offline. No files installed and no commands sent.')
