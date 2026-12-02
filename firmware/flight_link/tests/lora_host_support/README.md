# LoRa host regression support

Run from any directory with Python 3 and GCC with GNU-compatible linker support:

```text
python firmware/flight_link/tests/lora_host_support/run_host_checks.py --out <new-or-empty-output-directory>
```

Without `--out`, a new temporary directory is created. Use `--cc` to select a compiler. The runner builds the worker, legacy worker, flight control, and port IRQ host tests and writes commands, results, and executable hashes to `host_checks.json`. It never writes to historical output directories. The port test uses the local mock headers and `--allow-multiple-definition` to substitute fake radio/GPIO functions; it is not an RF test. The legacy shim supplies port functions missing from the older fixture. The E1-036 test sources and their support files must all be included in a checkout; untracked files are not included until versioned.
