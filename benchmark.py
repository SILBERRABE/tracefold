"""Generate deterministic noisy input in memory and report actual output sizes."""
import io
from tracefold import render, scan_log

repeated = b"ERROR retry limit reached in fetch_index\n" * 10_000
log = repeated + b"config.py:38\nKeyError: 'region'\n"
baseline = scan_log(io.BytesIO(repeated[:repeated.index(b"\n")+1]))
run = scan_log(io.BytesIO(log))
output = render(run, 1024, baseline=baseline)
assert len(output) <= 1024 and b"known ERROR x10000" in output
assert output.index(b"KeyError") < output.index(b"known ERROR")
print(f"{len(log):,} bytes -> {len(output):,} bytes ({100*len(output)/len(log):.2f}% retained)")
print(output.decode())
