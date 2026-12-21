# SPDX-License-Identifier: MIT
"""Run with python3 -IBS probe.py PATH_TO_PINNED_SCHEDULER. CPU model only."""
from hashlib import sha256
from pathlib import Path
import runpy
import sys

if not __debug__ or len(sys.argv) != 2:
    raise SystemExit(__doc__)
module = Path(sys.argv[1]).resolve()
assert sha256(module.read_bytes()).hexdigest() == "040e340554166d8531883f1b68c1a7a919b2f4cbb1881a5ffb9c9888432a02c0"
sim = runpy.run_path(str(module))
Dispatch = sim["AdaptiveDispatch"]
checked = 0
for initial in range(1, 33):
    for limit in range(1, 33):
        d = Dispatch(batch_limit=initial, total=130)
        d.step()
        d.set_batch_limit(limit)
        while d.step() is not None:
            pass
        assert d.boundaries == [0, 64, 128]
        assert d.consumed == list(range(130))
        assert all(b.first // 64 == b.last // 64 for b in d.history)
        checked += 1
print("width transitions with a partial final series", checked)

d = Dispatch(batch_limit=8)
d.step()
d.set_batch_limit(32)
second = d.step()
d.request_yield(1)
print("delayed demand at 1 us, already issued", d.next_attempt,
      "reported delay", d.last_yield_latency_us, "us, last batch ended at", second.end_us)
assert d.next_attempt == 40 and d.last_yield_latency_us == 0
assert d.step() is None
d.resume()
d.fail_unknown()
try:
    d.step()
except sim["UnknownOutcome"]:
    print("unknown blocks new work in memory")
else:
    raise AssertionError("unknown failed to block")
d.reconcile()
print("after argument-free reconciliation", d.step().first)
fresh = Dispatch(batch_limit=8)
print("fresh instance starts at", fresh.step().first)
d = Dispatch(batch_limit=32, total=64)
d.step()
d.step()
print("model us for 64", d.now_us, "64 times measured mean us", 64 * d.per_attempt_us)
