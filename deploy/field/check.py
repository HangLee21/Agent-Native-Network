"""Offline release checks. Requires Python 3.10+ and gcc (CC may override)."""
import copy
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

from prepare import ROOT, render, validate, verify


def test_archive(pkg, tmp):
    sys.path.insert(0, str(pkg/'gateway'))
    import recorder
    import sync
    records = tmp/'records'
    db = str(tmp/'progress.sqlite')
    gps = dict(valid=True, lat_e7=310000000, lon_e7=1210000000, alt_m=123)
    sample = dict(schema='lora.topology.v1', reports=[dict(gps=gps)])
    with patch.object(recorder.signal, 'signal'), \
            patch.object(recorder.urllib.request, 'urlopen', return_value=io.BytesIO(json.dumps(sample).encode())), \
            patch.object(recorder.time, 'sleep', side_effect=recorder.stop):
        assert recorder.record(records, 'offline', 1048576, 5) == 0
    file, = records.glob('*.jsonl')
    line = file.read_bytes()
    entry = json.loads(line)
    assert entry['observed_at'].endswith('+00:00') and entry['topology'] == sample
    with file.open('ab') as stream:
        stream.write(b'{"partial"')
    args = (str(records), db, 'fake', 'fake', 'archive.example.invalid')
    bad = subprocess.CompletedProcess([], 0, b'{"accepted":0}')
    good = subprocess.CompletedProcess([], 0, b'{"accepted":1}')
    with patch.object(sync.subprocess, 'run', side_effect=[bad, good]) as send:
        try:
            sync.once(*args)
        except ValueError:
            pass
        else:
            raise AssertionError('incorrect receipt advanced upload')
        assert sync.once(*args) == 1 and sync.once(*args) == 0
        assert [c.kwargs['input'] for c in send.call_args_list] == [line, line]
    print('PASS UTC, 3D, incomplete line, failure and resume')


def main():
    if not __debug__:
        raise SystemExit('run without -O')
    manifest = verify()
    cfg = json.loads((ROOT/'example.json').read_bytes())
    for change in ({'sysid': 0}, {'node': True}, {'rover': '../../'}, {'archive_host': 'bad%h'},
                   {'node': 255}, {'eui': 'not an EUI'}):
        try:
            validate({**cfg, **change})
        except ValueError:
            continue
        raise AssertionError(change)
    for field in ('mac', 'node', 'khz'):
        invalid = copy.deepcopy(cfg)
        invalid['nodes'][0][field] = 470500 if field == 'khz' else invalid['nodes'][1][field]
        try:
            validate(invalid)
        except ValueError:
            continue
        raise AssertionError(field)
    with tempfile.TemporaryDirectory() as folder:
        tmp = Path(folder)
        pkg = tmp/'example'
        render(cfg, pkg)
        for file in pkg.rglob('*.py'):
            compile(file.read_bytes(), str(file), 'exec')
        for name in manifest['files']:
            if name.endswith('.py'):
                compile((ROOT/name).read_bytes(), name, 'exec')
        assert json.loads((pkg/'radio.json').read_bytes()) == dict(cmd='lora_ref_config', frequency_hz=470200000, jitter_ms=1000)
        env = os.environ.copy()
        env.pop('ANN_CLOCK_DIR', None)
        env['PYTHONPATH'] = os.pathsep.join(map(str, [pkg/'control', pkg/'node', pkg/'gateway',
                                                     pkg/'gateway/tools/flight_link', ROOT/'tests', ROOT/'tests/fixture_worker']))
        src = ROOT/'firmware/src'
        field = src/'field_agent'
        exe = tmp/'wire.exe'
        subprocess.run([os.getenv('CC','gcc'), '-std=c11', '-I', str(src), '-I', str(field),
                        '-I', str(field/'lora_ref'), str(ROOT/'tests/wire.c'), str(field/'lrn1_frame.c'),
                        str(src/'mid.c'), '-o', str(exe)], check=True, cwd=tmp)
        for script, args in [('wire.py',[str(exe)]), ('test_mac.py',[]), ('verify_three.py',[]), ('test_clock.py',[])]:
            subprocess.run([sys.executable,'-B',str(ROOT/'tests'/script), *args], check=True, env=env, cwd=tmp)
        with patch.dict(os.environ):
            os.environ.pop('ANN_CLOCK_DIR', None)
            test_archive(pkg, tmp)
    print('Verified', len(manifest['files']), 'file digests')


if __name__ == '__main__':
    main()
