# FOLD356 · First read in the progress299 wait

The submitted fold (SHA-256 `aae6710dd1964bbd874067750313aa3a38e51b0dadfde08c8deb3e7eb7d83a2e`)
agreed with `advance(parse, None, raw, edge)` on all 631 synthetic comparisons
with valid argument types and nonnegative edges. These include malformed
records, the first exception and its arguments, failures after readiness,
and every byte prefix of a mixed stream. The original raised a descriptive
`ValueError` on 5 invalid buffers and 7 invalid edges. The reference raises
a bare `ValueError` on all 12. The experimental copy restores both bare
exceptions. All 643 comparisons now match. The existing advance and progress
tests and the five new tests passed together.

This candidate applies only to the initial snapshot of each output path
inside a single wait. It retains the full raw bytes, last stamp, last tile
count and exact count at or above the edge. It avoids building and rescanning
the row list. Splitting the input still allocates lines. Later reads use
the existing prefix and suffix checks, including reparse of an incomplete
tail. The full audit requires both per-row intervals and the resume map for
drain verification. The worker, wait and audit remain unchanged.

## Local synthetic measurement

Python 3.14.4, one buffer with 1,525 progress lines. Median thread CPU time
per call was 0.646 ms for the existing first read and 0.580 ms for the fold.
The 24 pairs alternate order, with eight calls per sample. This excludes I/O,
GPU work, subsequent reads and the full audit. It provides no estimate of
mining throughput or inference latency. Keep the candidate isolated.

Run from the repository root with `python3 -B`.

```python
from statistics import median
from time import thread_time_ns
from tools import verify_fleet_window as audit
from tools.experiments.gb202.window238.advance import advance
from tools.experiments.gb202.window238.fold356 import first

raw = b"".join(b"NPROG1 %d %d 1\n" % (10**15+i, i) for i in range(1525))
edge = 10**15 + 1523
methods = (lambda: advance(lambda b: audit._progress(b, {}), None, raw, edge),
           lambda: first(raw, edge, audit.require))
assert methods[0]() == methods[1]()
times = [[], []]
for n in range(24):
    for j in (n % 2, 1 - n % 2):
        start = thread_time_ns()
        for _ in range(8):
            methods[j]()
        times[j].append((thread_time_ns() - start) / 8)
print([round(median(t) / 1e6, 3) for t in times])
```
