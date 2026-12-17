# Compact checkpoint overlap

Test.12 preserves the test.11 compact field (1536×5120), 32 attempts per
group, 64 per seed, the K=4096 computation, proofs and on-disk format.
Launch with `start-compact.bat` on a dedicated GPU. For rollback, stop
cleanly and launch the previous version with its existing compact profile.
Only one process may own the journal. Keep its cold pages together with it.

## Change and recovery

The CUDA worker reserves each slot before submitting GPU work. Its stream
now reads indices into the tail of the pinned host staging allocation.
The extra pinned storage is 128 bytes for compact and 32 bytes for wide.
The device allocation is unchanged. For standalone compact only, after
enqueueing a complete group ending at attempt 63, the worker can renew the
reservation before it waits for the device. It uses the same worker thread,
CUDA stream and ledger writer. A failed operation drains queued device work
before the exception escapes. CPU and inference-controlled modes do not
use this path.

The journal still permits at most 512 skipped attempts after a crash.
The previous coverage must have run out, the entire current series must
be reserved, its earlier results must be misses and its last slot must
still be running. A completed series, another job, a late ACK or a regular
checkpoint invalidates eligibility. The new snapshot reserves at most
seven additional series. Future seeds do not enter the counters or the
live queue. The worker must observe all misses before moving to the next
covered series. Results still go through the full replay, independent
proof checks, durable intent and ACK protocol.

With uninterrupted misses, the first renewal is during the last group of
series 8. The next is during series 15. Before the first renewal, a crash
resumes at series 9. Just after renewal and before publishing the running
group, it resumes at series 16. In memory, processing still continues at
series 9. Clean disconnect at 513 attempts resumes at series 9, index 1.
Series numbers in this example start at one. Attempt indices start at zero.

The ledger and engine tests exercise copies of the actual on-disk snapshots
at these boundaries. They also cover cancellation of the reservation by
a verified find, ACK, opt-out, an incomplete group and a delayed renewal.

## Timing the gap

Two separate diagnostic binaries measured a fixed target-one loopback job
for 24 seconds on one RTX 5080 Laptop GPU. Record CUDA events before
clearing the indices, after the last scan and after copying the indices
to the host. Measure the next gap from this last event to the following
group's first event. Compute the fraction as total gap time divided by
the sum of gap, scan and readback time. Also measure the host interval
from the end of one stream synchronization to the entry into the next
batch callback. Drop the first 32 and last two groups from each run.

| Build | Groups | Mean GPU gap µs | Gap fraction | Mean D2H interval µs | Host gaps above 1 ms |
|---|---:|---:|---:|---:|---:|
| Test.11 instrumented | 1659 | 1069.3 | 7.58% | 174.3 | 104 |
| Candidate instrumented | 1645 | 523.2 | 3.68% | 6.5 | 0 |

The 104 long host gaps averaged 9.49 ms. The GPU interval measures gaps
on the miner stream, including scheduling and instrumentation effects.
This diagnostic pair alone showed no throughput gain (72.71 versus 72.11
TH/s). Compare uninstrumented workers separately.

## Correctness

The release passed 25 Linux and 13 Windows CTest cases and the 103 Python
tests for supervisors, measurement and control. With the pinned official
checker, both compact and wide passed 66 of 66 all-hit loopback proofs
across a seed boundary. Nonbatch context-reclamation tests passed two
proofs each at 1024² and 1024×8192. See [compact reproduction](compact-panel.md)
and [the reference procedure](verified-receipts.md).
The CPU-only replay ran 19 transport and 15 recovery scenarios with
45 submitted proofs checked independently. The separate compact ledger
tests cover the new write boundaries. No physical power loss was induced.

## Counted work

Use the same physical RTX 5080 Laptop GPU and unchanged clocks and power
policy. Under the existing exclusive GPU lease, run one Windows worker at
a time. Each process receives the same v3 local job with target one and a
fresh journal. One attempt is 32,212,254,720 MACs. Run in the order shown
using the given timer with this command.

```sh
python -IB tools/bench_panel_rate.py --miner "$EXE" --device 0 --compact --batch --seconds "$TIMER"
```

| Order | Build | Timer s | Attempts | Elapsed s | Wall TH/s | Timer TH/s |
|---:|---|---:|---:|---:|---:|---:|
| 1 | 11 | 27 | 61280 | 29.640 | 66.599 | 73.110 |
| 2 | Candidate | 27 | 62816 | 27.286 | 74.156 | 74.942 |
| 3 | Candidate | 27 | 63680 | 27.301 | 75.136 | 75.973 |
| 4 | 11 | 27 | 61728 | 27.376 | 72.633 | 73.644 |
| 5 | 12 | 32 | 73568 | 33.024 | 71.759 | 74.056 |
| 6 | 11 | 32 | 72192 | 32.247 | 72.115 | 72.671 |
| 7 | 11 | 32 | 70720 | 32.262 | 70.612 | 71.189 |
| 8 | 12 | 32 | 73292 | 33.260 | 70.982 | 73.778 |

SHA-256 of the miners, in order of first use

* Test.11 `5ad0f09d3cef67cb41e17a4710a69d9e2b40899609c8a9ac26b504a5e79306d5`
* Candidate `465432dd68d5516944693ded8b1667e6f4fd306fb736ffc99fee44440f985c7e`
* Test.12 `672db52a9d720e4dfd821dfffe14929229f9bf5d32e49c203ecba7e9c520b40e`

The clean test.12 rebuild also tolerates a late host callback for an
already settled series. The timed launch path does not use this fallback.
The 27 s candidate pair averaged 75.458 versus 73.377 TH/s. The 32 s
release pair averaged 73.917 versus 71.930 TH/s. Across the two series,
work divided by 118 configured seconds per side was 74.622 versus 72.592
TH/s (+2.80%). Dividing by elapsed process time gave 72.849 versus
70.487 TH/s. All four adjacent pairs favored the new code on the timer.
Including startup and shutdown, the first pair of the clean rebuild
favored test.11. The number of trials and normal clock drift limit
precision. These counts do not measure verified solution delivery.

## Same-target Pearl comparison

On the same RTX 5080 Laptop GPU use the [capture and offline verification
procedure](verified-receipts.md), a fresh working directory per run,
target 2^210, certificate version 3 and the same synthetic job header.
Pass `--seconds 110` for both miners and `--compact --batch` only for
NEURO. Add `--compact` when verifying its captures. SRBMiner-MULTI
3.9.2 used intensity 31 with CPU mining off. The order and 20 s exclusion
were fixed before capture. The first 20 s and last 90 s share one job
in each trial. Keep clocks and power policy unchanged.

| Order | Miner | First s | All verified | Last 90 s | Activity % | SM MHz | W |
|---:|---|---:|---:|---:|---:|---:|---:|
| 1 | SRBMiner | 12.021 | 156 | 147 | 85.45 | 1598 | 85.95 |
| 2 | Test.12 | 2.142 | 106 | 91 | 86.56 | 1576 | 92.18 |
| 3 | Test.12 | 1.007 | 128 | 104 | 85.96 | 1567 | 93.94 |
| 4 | SRBMiner | 10.576 | 161 | 147 | 82.06 | 1583 | 86.82 |

[Receipt timestamps and mean telemetry](compact-checkpoint-receipts.json)
cover 551 distinct solutions. Each passed the pinned official verifier.
The uniqueness check used both roots and selected rows across all four
runs. Activity, SM clock and power are based on 178 NVML samples per
trial in the final 90 s. Across 220 s per engine, NEURO delivered 234
solutions and SRBMiner 317. The final 180 s per engine yielded 195
and 294, a 33.7% deficit for NEURO. Hit counts include delivery cost
and random variation. They do not determine exact device rates or prove
any improvement relative to the shorter test.11 comparison. The gap
to SRBMiner remains open.

## Live Kryptex EU check

Use the release's `start-compact.bat` with a private Pearl profile and
`NEURO_MAX_SECONDS=118`. Count completed tiles at 524,288 MACs each.

| Trial | Jobs | Attempts | Tiles | Found | Sent | Accepted | Rejected | Stale | Lost | Timer TH/s |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 4 | 276672 | 16998727680 | 2 | 2 | 2 | 0 | 0 | 0 | 75.527 |

Exit was normal. Elapsed process time was 119.181 s (74.779 TH/s)
including startup and shutdown. Lease restoration succeeded. The two
acknowledgements confirm interoperability in this run. They are too few
to estimate long-run earnings.
