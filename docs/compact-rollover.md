# Preparing the next compact series while CUDA is busy

Standalone compact mining uses one GPU worker, one CUDA stream and
one journal writer. It groups 32 attempts, with 64 attempts per seed.
At the transition from attempt 63 to attempt 0, the worker used to
clear up to 64 previously mutated rows, update the keyed A tree for
their 1 KiB chunks and then prepare the first row for the next series.
This happened after the device had finished scanning.

The [pre-wait hook](compact-checkpoint.md) already runs on the worker
thread after staging the final row and submitting all GPU reads.
It now also clears those rows and updates the tree while CUDA finishes
the group. This path requires the last attempt's current signal stamp.
The zero tree has no usable stamp. The next preparation can reuse it
only with a matching key, buffer and shape. A rewind or a winner in
the final group reconstructs its exact prefix and obtains a fresh
stamp before the ordinary independent checks. A failure during mutation
leaves the cache invalid. Neither the resident B panel nor the journal
format changes. The worker does not claim another seed early.

The hook is limited to complete compact batches with further work
permitted by the attempt cap. It does not run in controlled mode,
in wide or square profiles, or for a short producer that stopped
before completing the batch. The previous binary and journal remain
usable after a clean stop.

## Timing the boundary on the RTX 5080 Laptop GPU

Use a separate diagnostic build for the single timed run below.
The build had SHA-256
`23902f33dea944102588e15ee6e2daedb3dc19f764f69c70082b193ccb2160fa`. Keep the ordinary
clock and power policy. Grant one GPU lease to the bounded process
tree. Use a fresh journal and the target-one loopback job.

```sh
python -IB tools/bench_panel_rate.py --miner "$DIAGNOSTIC" --device 0 --compact --batch --seconds 34
```

* Number complete pre-wait callbacks from zero. Keep the existing
  ledger extension on each. Run the new reset only on positions 1
  and 2 modulo 4. Require the exact final stamp and a successful
  reset on these two positions. This alternates the order of pairs.
* In `scan_cuda_batch`, time the first call to `next()` with the
  host steady clock. Record events on the miner stream before the
  index clear and immediately after the final index readback. After
  the usual stream synchronization measure the gap from the previous
  readback to this clear, and the interval from this clear through
  readback. Use two alternating end events to retain the previous
  timestamp. Record every batch in order.
* 2,615 batches completed. Check alternating indices 0 and 32. For
  zero-based batch numbers 34, 36, …, 2612 use the **previous**
  boundary's callback number (batch number / 2 minus one). The
  series duration includes both preceding batch intervals, their
  middle gap and the measured rollover gap. Use odd batches 33
  through 2611 for the ordinary 31 to 32 transition.

| Boundary | Count | First preparation median µs | Stream gap median µs | Mean gap µs | Gap p95 µs | Mean series ms |
|---|---:|---:|---:|---:|---:|---:|
| 63 to 0 without reset | 645 | 379.30 | 722.27 | 864.73 | 1402.02 | 26.185 |
| 63 to 0 with reset | 645 | 23.00 | 346.37 | 385.91 | 559.23 | 25.650 |
| 31 to 32 | 1290 | 22.90 | 341.44 | 369.99 | 537.50 | — |

The median rollover gap fell by 375.9 µs. Mean series time fell
by 0.535 ms. Splitting each arm into five successive groups of 129
observations gave changes in series throughput of +1.82%, +1.80%,
+1.92%, +2.22% and +2.66%. The CUDA events measure this stream's
gap including scheduling and diagnostic overhead. They do not measure
whole-device idle time. The ordinary builds below contain no diagnostic
events or alternating switches.

## Comparing the ordinary builds

Repeat two series of four separate worker launches with the same
driver and hardware. Use the same command with `--seconds 26` and
the indicated executable. Each launch starts with a fresh journal and
no controller. The first series runs 20, 21, 21, 20. The second runs
21, 20, 20, 21. Use the same device settings and one GPU worker at a time.
The 26 s rate divides attempts times 32,212,254,720 MACs by the
configured duration. The wall rate includes process startup and exit.

* Test.20 SHA-256 `a134b3653ee90fbe7732d1f06846a8a9487c12721840817796d8460137003c15`
* Candidate SHA-256 `6350d92a99af25b1af9460c553ed3e2df3cade32c16b6350194f528031eeebd5`

| Order | Build | Attempts | Elapsed s | Wall TMAC/s | Timer TMAC/s |
|---:|---|---:|---:|---:|---:|
| 1 | 20 | 63072 | 28.6600 | 70.889 | 78.142 |
| 2 | 21 | 63808 | 26.2887 | 78.186 | 79.054 |
| 3 | 21 | 64032 | 26.2450 | 78.591 | 79.331 |
| 4 | 20 | 63424 | 26.2723 | 77.764 | 78.578 |
| 5 | 21 | 64256 | 28.6776 | 72.176 | 79.609 |
| 6 | 20 | 65344 | 26.3256 | 79.956 | 80.957 |
| 7 | 20 | 63712 | 27.2971 | 75.184 | 78.935 |
| 8 | 21 | 64825 | 26.3473 | 79.255 | 80.314 |

Over 104 configured seconds each, test.20 completed 255,552
attempts at 79.153 TMAC/s. The candidate completed 256,921 at
79.577 TMAC/s (+0.54%). It led in three of the four adjacent pairs.
The total process times were 108.555 s and 107.559 s for 75.832
and 76.944 TMAC/s respectively (+1.47%). Startup times varied.

## Steady counters

The optional `--warmup` argument to `tools/bench_panel_rate.py`
enables a worker progress trace. Omit it for the original console
measurement. The worker's first monotonic clock sample is the origin.
Use the first and last complete counter samples in the interval
from the chosen warmup to the configured stop. Both endpoints must
be within 250 ms of the requested boundaries. Drop no time between
them, including stalls. Reject invalid tiles, decreasing counters,
non-monotonic timestamps, a controlled process or a missing boundary.
Use a warmup shorter than the total timer by at least two seconds.
A stalled worker with a valid trace gets zero for the stalled interval.

```sh
python -IB tools/bench_panel_rate.py --miner "$EXE" --device 0 --compact --batch --seconds 65 --warmup 10
```

This separate series uses the same script for both binaries.
Read `samples[0].steady` for the deltas below. The wall and configured
rates still use the final counters for the entire process.

| Order | Build | Samples | Start s | End s | Attempts | TMAC/s |
|---:|---|---:|---:|---:|---:|---:|
| 1 | 21 | 874 | 10.00087 | 64.96704 | 135680 | 79.514 |
| 2 | 20 | 873 | 10.05321 | 64.96611 | 139072 | 81.581 |
| 3 | 20 | 874 | 10.05570 | 64.93735 | 138464 | 81.270 |
| 4 | 21 | 874 | 10.01403 | 64.95322 | 141408 | 82.911 |

Pooling completed work over sampled seconds gives 81.425 TMAC/s
for test.20 and 81.212 TMAC/s for the candidate (−0.26%).
Each won one pair. This reverses the small difference in the short
runs. Separate launches alone do not establish which is faster.

## Matched timing within one worker

Use a separate diagnostic binary, SHA-256
`4a6b9b8204884609c8f9fde9202dbf15cdca76607916f28ca56ba450af5645e9`.
Repeat the target-one command above with `--seconds 110` and omit
`--warmup`. Retain the release CUDA code. Only instrument
`run_miner` on the host. Require full 32-attempt batches and a
successful stamp reset on each enabled transition.

1. Take a steady clock timestamp on entering the final batch of
   each 64-attempt series, immediately before installing the
   pre-wait callback. The elapsed time to the next such timestamp
   covers 64 attempts including the rollover. Charge it to the
   callback at the beginning of that interval. Keep the existing
   journal extension in both arms. Write durations only after the
   worker has finished.
2. Alternate between ordinary replay (A) and advance reset (B) in
   blocks of 16 such intervals. Repeat A B B A B A A B. One cycle
   contains 128 intervals, split equally between the two variants.
3. Exclude one full warmup cycle and the trailing incomplete cycle.
   Divide 64 × 32,212,254,720 MACs by the mean interval in seconds
   for each variant. This comparison shares a worker process,
   kernel, GPU and job. It uses no CUDA timing events.

The 274,048 attempts supplied 4,281 complete intervals. After excluding
the first 128 and last 57, 32 matched cycles remained. Each variant
accounted for 2,048 intervals of 64 attempts. The mean interval fell
from 25,706.49 to 25,380.14 µs. Rates were 80.197 and 81.228 TMAC/s
respectively (+1.29%). Advance reset led in 29 of 32 cycles. Median
change per cycle was +0.99%, with individual changes from −2.05% to
+4.36%.

Together with the shorter stream gap this supports keeping the
change in a test build. The separate-process results show the size
of the run-to-run variation. None of these target-one measurements
updates the [paired test.20 comparison with SRBMiner](compact-comparison.md).
Use the same-target proof procedure for that comparison.

## Correctness

The host tests check early, foreign, zero and repeated stamps, reuse of
the B panel, replay with the same or a new seed, replacement of the
job and reuse of the keyed tree. The full engine test checks the cache
state before returning the simulated batch indices. At a cap of 64
the last signal remains current. With work permitted past the rollover
the old stamp is stale and the journal still has the same crash and
clean recovery positions as before.

All 93 checked native and build inputs matched on the Linux and Windows
hosts. The source check, arithmetic fixture check, 25 Linux and 15 Windows
CTest cases and 127 selected Python tests passed. The separate CPU
replay checks covered 19 transport and 15 recovery scenarios with 45
independently verified submissions.

Follow the [compact and wide rollover procedure](compact-occupancy.md)
using the uninstrumented binary and fresh capture directories. The
pinned checker verified all 66 submissions in each geometry across a
change of seed. These are local all-hit jobs. No public credit is
inferred from them.
The three separate nonbatch `--reclaim` cases at 1024², 1024 × 8192
and 1536 × 5120 delivered two checked proofs each across a context
release. This forced-release test leaves the default retain policy in
place. The standalone changes did not use an inference service.

## Windows package

`v0.4.0-test.21-5b6a545` uses commit
`5b6a54551a315f3c85c80cf4cc6031d2a833bbad`.
The miner has the candidate SHA-256 above. The package includes
29 files in its SHA-256 manifest and a separate manifest file.
To run under the existing private 1024² CUDA profile on a dedicated
GPU use `start-compact.bat`. To return to test.20, use Q, wait
for exit and start its launcher under the same account. Do not start
a second worker against a live journal.

### Job replacement

Use the [two loopback orderings](compact-digest.md#job-changes)
with fresh private working directories. Validate each submitted
proof against its own header using the pinned checker. Each run
received five jobs. The four productive jobs returned three valid
solutions each.

| First message | Attempts | Tiles | Found | Sent | Local ACK | Verified |
|---|---:|---:|---:|---:|---:|---:|
| ACK | 22060 | 1355366400 | 12 | 12 | 12 | 12 |
| Notification | 22508 | 1382891520 | 12 | 12 | 12 | 12 |

Neither run reported a rejection, discarded share or uncertain outcome.

### Kryptex EU

Use `NEURO_MAX_SECONDS=118` and the compact batch launcher under the
same lease and bounded process supervisor. Record the final process
counters and divide completed attempts times 32,212,254,720 MACs by
the timer duration. This is the worker's Pearl TH/s convention.
The count of pool-accepted shares is a separate observation.

| Trial | Jobs | Attempts | Tiles | Found | Sent | Accepted | Rejected | Stale | Unknown | Timer TH/s |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 5 | 292576 | 17975869440 | 0 | 0 | 0 | 0 | 0 | 0 | 79.869 |
| 2 | 4 | 296195 | 18198220800 | 1 | 1 | 1 | 0 | 0 | 0 | 80.857 |

Over 236 timer seconds the worker completed 588,771 attempts at
80.363 TH/s. Process lifetimes totaled 239.860 seconds for 79.070 TH/s
including startup and exit. The pool acknowledged the only submission
in the second trial. This confirms delivery for the package. A single
share cannot establish a sustained pool rate or parity with SRBMiner.

Both processes exited cleanly and the previous stopped state was
restored. All 29 manifest hashes matched before and after the tests.
The private profile and journals remain outside the package.
