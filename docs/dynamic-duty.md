# Response to changing inference grants

## Motivation

In [four-GPU run 10](fleet-window.md), on device 2 the requested
duty rose from 8 to 17 per thousand. The completed-work counter was still
unchanged 501 ms later at 41 per thousand. Two additional attempts first
appeared in the next sample at 551 ms.
Timestamps alone do not identify the cause of each plateau. The worker
had a specific delay that could persist through multiple updates. It
calculated a deadline when an attempt finished and kept that deadline
until a full grant or the end of the wait.

The new timer measures the wall duration of the synchronous arithmetic
callback, including its transfers and device wait. It excludes CPU setup,
queueing, journal flushes and proof publication. The old 10 ms cap could
charge just 10 ms for a contended call taking 40 ms. At 100 per thousand
that would schedule only 90 ms of rest. This case now schedules 360 ms.
When duty changes during a wait, it converts only the remaining wait
using the old rate divided by the new rate. A reduction makes the wait
longer. An increase makes it shorter. A hold or missing signal still
blocks launches, a full grant allows immediate work and time spent
idle never accumulates a burst of credits. Buffers and context retain
the same default lifetime. No controller protocol or batching change.

In the deterministic native test, a 9 ms attempt at 9 per thousand
initially owes 991 ms. At 250 ms the rate rises to 19. At 311 ms it
rises to 29. The deadline moves first to 601 ms and then to 501 ms.
If the rate falls to 10 at 401 ms the deadline moves back to 691 ms.
These are timer calculations, separate from actual scheduling delays.

## Replay on the RTX 5080 Laptop GPU

Use one Windows worker at a time with the exclusive lease, a fresh local
job and the ordinary 1024² CUDA mode. Run

```sh
python -IB tools/bench_duty_replay.py --miner "$EXE" --device 0
```

The embedded schedule contains changes in the first device's grants
in calls 4, 5 and 6 of run 10. All four devices received the same grants.
Changes and end times are rounded to the nearest millisecond from the
earliest request start in each call. Begin every call at zero. Use 3 s
of warmup and a full 1 s grant after each call. Then stop refreshing
the final positive grant and require the worker to detect signal loss.
The target-one job measures progress on a real single GPU with the
recorded signal. No model is loaded in this replay. It cannot establish
a change to vLLM throughput or first-token latency.

Use completed attempt counts. The first count for each partial window is
the last stable hold sample so the first new completion is included. The
last count is sampled at least 10 ms before the next idle grant. Hold
checks exclude the first 200 ms to allow in-flight work to drain. Resume
checks use samples 200 to 950 ms after the idle grant. A missing signal
must block launches after the 350 ms TTL. The test checks both the lost
state and unchanged counters at 600 to 1300 ms after the last update.

| Order | Worker | Call 4 | Call 5 | Call 6 | Hold delta | Resume deltas | Expired |
|---:|---|---:|---:|---:|---:|---|---|
| 1 | Test.12 | 153 | 87 | 12 | 0 | 3285, 3222, 2394 | Yes |
| 2 | New | 144 | 91 | 8 | 0 | 3164, 2370, 2683 | Yes |
| 3 | New | 118 | 119 | 9 | 0 | 3182, 2583, 2700 | Yes |
| 4 | Test.12 | 129 | 103 | 1 | 0 | 3136, 2807, 2966 | Yes |

Every partial and resume phase advanced and every measured hold stopped
advancing. The new build completed 489 attempts in partial windows against
485 for test.12. The two samples per worker do not establish an increase
in throughput. The purpose of the new timer is to obey updated grants and
charge the duration of a slow call accurately. Full-grant work can also
vary with checkpoint timing, clock and power.

A worker can still be in the middle of one synchronous call at the instant
of an urgent pause. A new valid frame is normally read on the next 3 ms
poll. An absent, malformed or expired permit blocks new launches when
observed. Neither condition interrupts an already executing kernel.

## Continuous synthetic decoding

Test.12 executable SHA-256
`672db52a9d720e4dfd821dfffe14929229f9bf5d32e49c203ecba7e9c520b40e`.
Test.13 executable SHA-256
`fecaab6f513a7df0381112971fb95a6fb8bbd3239cd0c94bf2707c5e1eaaf7b7`.

This stress check used the helper functions in `tools/bench_inference.py`
in one PyTorch process with the same model for all six phases. Keep the
same lease. Use device 0, FP16, 8 layers, batch 2, prompt 1024, 640 decode
steps, no idle gap, and 12 s per phase. Follow the two warmups in
`main()`. Use `measure` without a miner at the beginning and end.
Between them call `alongside` with a fresh `Policy` for each miner in
the order below, using the ordinary 1024² CUDA mode. Set the TTFT guard
to 1.25 × baseline p95 and the ITL guard to 1.12 × baseline mean using
the first sample (7.5993 and 3.3808 ms here). Do not recalibrate between
phases. Every worker exited normally and no control interval exceeded TTL.

| Order | Worker | TTFT p50 ms | TTFT p95 ms | ITL mean ms | ITL p95 ms | Decode tok/s | Mining TH/s |
|---:|---|---:|---:|---:|---:|---:|---:|
| 1 | Off | 5.706 | 6.079 | 3.019 | 5.284 | 662.6 | — |
| 2 | Test.13 | 6.388 | 7.847 | 3.053 | 6.138 | 655.2 | 0.0159 |
| 3 | Test.12 | 6.613 | 8.393 | 3.532 | 7.258 | 566.3 | 0.0113 |
| 4 | Test.12 | 6.344 | 8.192 | 3.460 | 7.529 | 578.0 | 0.0160 |
| 5 | Test.13 | 6.342 | 8.862 | 3.733 | 8.086 | 535.8 | 0.0032 |
| 6 | Off | 5.965 | 8.620 | 3.465 | 7.624 | 577.2 | — |

The final baseline itself lost 12.9% of the initial decode rate.
Test.13 fell 1.1% and 7.2% below the neighboring baselines, respectively.
The first-token guard is reactive and cannot prevent every excursion.
This is evidence of controlled work under contention with substantial
timing drift. It does not qualify this version for use with production
vLLM. No additional Gooxi runs were made.

The build passed 25 Linux and 13 Windows CTest cases and 107 Python
checks. The independent official checker accepted 66 of 66 local proofs
on each of the compact and wide batch paths and two per nonbatch
context-reclamation test. Those checks use separate jobs.

### Reproducing the paired decoder run

Save this as a script in a scratch copy of the release root containing `tools/` and run
`python -IB paired.py OLD_EXE NEW_EXE` with that GPU's existing lease
and a bounded process supervisor. Use a CUDA-enabled PyTorch install.
The inputs are generated locally. Both arguments must be trusted NEURO
executables.

```python
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import torch

sys.path.insert(0, str(Path(__file__).resolve().parent / "tools"))
import bench_inference as bench
from inference_control import Policy

deadline = bench.CLOCK() + 100
torch.cuda.set_device(0)
args = SimpleNamespace(batch=2, device=0, prompt=1024, decode=640,
                       gap_ms=0, cols=1024, seconds=12)
miners = {12: Path(sys.argv[1]).resolve(strict=True),
          13: Path(sys.argv[2]).resolve(strict=True)}
limits = None
with torch.inference_mode():
    step = bench.build_step(torch, args)
    for _ in range(2):
        step(0)
        for t in range(args.prompt, args.prompt + 32):
            step(t)
    for build in (0, 13, 12, 12, 13, 0):
        if build == 0:
            row = bench.measure(args, torch, step, bench.CLOCK() + args.seconds)
            if limits is None:
                limits = dict(ttft_ms=row["ttft_ms"]["p95"] * 1.25,
                              itl_ms=row["itl_ms"]["mean"] * 1.12)
        else:
            args.miner = miners[build]
            row = bench.alongside(args, torch, step, Policy(**limits), deadline)
        print(json.dumps([build, row], allow_nan=False), flush=True)
```

## Standalone pool check

On the RTX 5080 Laptop GPU the packaged Windows test.13 executable
(`fecaab6f513a7df0381112971fb95a6fb8bbd3239cd0c94bf2707c5e1eaaf7b7`)
ran `start-compact.bat` under the GPU lease with the owner's local
Kryptex EU profile and `NEURO_MAX_SECONDS=118`. This was a separate run
without an inference controller or decoder. The process exited with
code 0 before its watchdog deadline and the prior stopped state of
SRBMiner was preserved.

| Trial | Jobs | Attempts | Tiles | Found | Sent | Accepted | Rejected | Stale | Lost | Timer TH/s |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 7 | 271008 | 16650731520 | 2 | 2 | 2 | 0 | 0 | 0 | 73.981 |

Each compact 1536 × 5120 attempt completes 61,440 tiles at 524,288
MACs per tile. The same total divided by the 120.643 s launcher lifetime
gives 72.360 trillion MAC/s. These are arithmetic rates. Two accepted
shares confirm the live path but cannot establish parity with SRBMiner.
See the [matched proof counts](compact-checkpoint.md) for the comparison
on the preceding build.
