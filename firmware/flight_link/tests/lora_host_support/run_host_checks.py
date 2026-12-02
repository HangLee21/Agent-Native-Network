"""Build and run the E1-036 host regressions without historical outputs."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

support = Path(__file__).resolve().parent
root = support.parents[3]
tests = root / 'firmware/flight_link/tests'
tree = root / 'firmware/flight_link/mid_baseline'
field = tree / 'field_agent'

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--out', type=Path, help='new or empty directory for logs and executables')
parser.add_argument('--cc', default='gcc', help='C compiler (default: gcc)')
args = parser.parse_args()
out = args.out.resolve() if args.out else Path(tempfile.mkdtemp(prefix='lora-host-checks-'))
if out.exists() and any(out.iterdir()):
    parser.error('output directory must be empty')
out.mkdir(parents=True, exist_ok=True)

includes = ['-I' + str(p) for p in [tests / 'stubs', field / 'lora_ref/vendor/lr11xx/src',
            tree, field, field / 'lora_ref', field / 'display/mid_display/include']]
common = [args.cc, '-std=c99', '-O2', '-Wall', '-Wextra', '-Werror',
          '-ffunction-sections', '-fdata-sections', '-Wl,--gc-sections']
worker = ['-DLREF_WORKER_TEST', '-Wno-unused-function', '-Wno-unused-variable']
cases = {
    'downlink_worker': (worker + includes, [tests / 'test_lora_downlink.c', field / 'lora_ref/recovery.c', field / 'lora_ref/flight_control.c']),
    'legacy_worker': (worker + includes, [tests / 'test_lora_worker.c', support / 'worker_compat_shim.c', field / 'lora_ref/recovery.c', field / 'lora_ref/flight_control.c']),
    'flight_control': (includes, [field / 'lora_ref/test_flight_control.c', field / 'lora_ref/flight_control.c']),
    'port_irq': (['-DLR11XX_DISABLE_WARNINGS=1', '-Wl,--allow-multiple-definition', '-I' + str(support / 'stubs')] + includes,
                 [tests / 'test_lora_port_downlink.c'] + [field / 'lora_ref/vendor/lr11xx/src' / name for name in ('lr11xx_radio.c', 'lr11xx_system.c', 'lr11xx_regmem.c')]),
}
results = []
for name, (flags, sources) in cases.items():
    exe = out / (name + ('.exe' if sys.platform == 'win32' else ''))
    cmd = common + flags + [str(p) for p in sources] + ['-o', str(exe)]
    entry = {'case': name, 'compile_command': cmd}
    try:
        compiled = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
        entry.update(compile_exit=compiled.returncode, compile_output=compiled.stdout + compiled.stderr)
        if compiled.returncode == 0:
            tested = subprocess.run([str(exe)], capture_output=True, text=True, timeout=30)
            entry.update(test_exit=tested.returncode, test_output=tested.stdout + tested.stderr,
                         exe_sha256=hashlib.sha256(exe.read_bytes()).hexdigest())
    except (OSError, subprocess.TimeoutExpired) as exc:
        entry['error'] = str(exc)
    results.append(entry)
    print(name, 'PASS' if entry.get('test_exit') == 0 else 'FAIL', flush=True)
    if entry.get('test_exit') != 0:
        break
(out / 'host_checks.json').write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding='utf-8')
print('Results:', out)
sys.exit(0 if len(results) == len(cases) and all(x.get('test_exit') == 0 for x in results) else 1)
