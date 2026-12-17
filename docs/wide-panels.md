# Pearl v3 wide CUDA panels

The default remains 1024 × 1024. With CUDA, select rows 1024 and cols 2048
4096, 8192 or 16384 in a separate profile with its own journal. Each width uses a single committed Bt matrix.
Every tile still covers 8 × 16 × 4096 MACs. A proof still opens just the
selected rows and columns. Journal identity includes the panel dimensions.
The CLI rejects these widths on the CPU backend.

On a single RTX 5080 Laptop GPU on Windows, CUDA 13.2, the pre-pipeline
kernel and synthetic v3 zero-B job gave these results. The same worker and
clock settings were used, with one process at a time. Six 15 s windows ran
in the order 1, 2, 4, 4, 2, 1. Dividing by the configured window includes
startup and allows some end-of-window scheduling error (50 ms polling).

| Columns | Completed attempts per 15 s | Median TH/s |
|---:|---|---:|
| 1024 | 53289, 56001 | 15.647 |
| 2048 | 39814, 39520 | 22.716 |
| 4096 | 26041, 25323 | 29.414 |

These values count completed MACs on the loopback job with a target of one.
No power measurements or live shares are implied. At each wider setting
two distinct CUDA proofs were captured in a separate low difficulty test.
All four passed the pinned upstream proof checker on Linux
(0dbdb2ffd8b81193a5079bb67a59aecc10ad501c). The 4096 case also exercised
explicit context release and subsequent resumption.

```sh
python tools/test_miner_loopback.py --miner "$MINER" --backend cuda --cols 4096 --capture-dir "$NEW_DIR" --reclaim
python tools/test_miner_loopback.py --verify-dir "$NEW_DIR" --cols 4096 --reference "$CHECKER"
```

For unattended instrumentation, --progress replaces the console display with
NPROG1 records every 50 ms, then the ordinary final counters. Fields are
steady-clock nanoseconds, cumulative completed tiles, and observed gate duty
in permille. -1 indicates missing fresh control and -2 is standalone mode.
Drain stdout continuously. On Linux, compare CLOCK_MONOTONIC timestamps only
within the same host and time namespace. The streaming measurement utility
tools/bench_vllm_residual.py counts completed work strictly between the first
and last token-bearing events. It reports token intervals estimated from
usage separately from measured SSE chunk gaps.

## Pipelined SM120 kernel

Tested a two-stage asynchronous global-to-shared copy, XOR-swizzled panel
addresses, and 32×32 outputs per warp with live accumulators across all 32
milestones. The 1024² case uses 64×64 blocks and wider panels use 128×64
blocks. The earlier kernels still handle small shapes and unaligned buffers.
Compared complete int32 matrices and transcript words on the same inputs
for eight variants against the previous kernel at widths 1024 and 4096.
Two more wide proofs passed the independent v3 check including a context
release between submissions.

On the same laptop with 1024×4096, a paired BAAB test used the loopback
job above, 28 s per window, with the original kernel as A. Attempt counts
were 65030 (B), 49239 (A), 48896 (A), and 61313 (B). Median throughput
went from 30.106 to 38.760 TH/s (+28.7%). The compiled pipeline worker
also completed a separate real TLS session. In 120.67 s wall time it
received 7 jobs, completed 264971 attempts and submitted one share that
the pool accepted. Local elapsed work was 37.72 TH/s. A single share
establishes interoperability only. The pool rate is statistically uncertain.

## Per-lane tile ownership in 0.4.0

A 128×128 CTA processes K64 panels. During input staging, permute the
rows and columns within each 64×64 warp region so each lane owns all
128 words of a single logical 8×16 tile. This preserves coordinates in the
final matrix, the sequence of 32 transcript words per tile and the existing
proof layout. On SM120 the selected variant loads two K32 fragments before
the MMAs. A third shared-memory stage had little effect on this laptop.
The default square profile retains its smaller 64×64 CTA.

A second paired test used 4096 columns, 26 s per run, same local job.
The preceding pipeline completed 52115 and 56256 attempts (35.804 TH/s
median). The lane-local variant completed 65408 and 63163 (42.478 TH/s
median), up 18.6%. A separate sweep on the new variant gave these results.

| Columns | Attempts per 16 s | Median TH/s | Explicit worker buffers, MiB |
|---:|---|---:|---:|
| 4096 | 37824, 37683 | 40.538 | 28.16 |
| 8192 | 23182, 24385 | 51.075 | 48.16 |
| 16384 | 7392, 7616 | 32.229 | 88.16 |

Buffer counts are estimates excluding the driver, context and allocator.
A larger job also increases worst-case latency to yield between attempts.
For interactive co-location prefer the default width pending measurements
on that specific workload. The standalone Windows start-wide.bat passes
--wide to the normal executable. A CUDA 1024² base profile is required.
The option selects 8192 columns in memory, appends .wide8192 to the ledger
path and preserves the original profile. Do not mix a hand-edited wide
ledger with an older executable. For an explicit width in a custom profile,
provide a distinct journal name.

### Reproduction

Build from a clean output directory. Incremental MSVC/Ninja compilation
left an outdated C++ validator during one development build. Clean rebuild
and the actual ledger test caught and resolved this. Under the exclusive
GPU lease, with a new capture directory for each run, execute the following.

```sh
python -IB tools/bench_panel_rate.py --miner "$MINER" --seconds 16 --cols 4096 8192 16384 16384 8192 4096
python -IB tools/bench_panel_rate.py --miner "$MINER" --seconds 62 --cols 8192 8192 --wide
python -IB tools/test_miner_loopback.py --miner "$MINER" --backend cuda --cols 8192 --wide --reclaim --capture-dir "$NEW_DIR"
python -IB tools/test_miner_loopback.py --verify-dir "$NEW_DIR" --cols 8192 --reference "$CHECKER"
```

The rate tool reports both configured interval and wall time through
process exit. The tables above use configured intervals. Same host, one
RTX 5080 Laptop GPU, unchanged power and clocks, no other miner running.
Keep the seed progression and synchronized timing in mind when comparing
another backend. For 0.4.0, all ten GPU proofs across five widths passed
the isolated upstream checker. The 8192 capture used --wide and confirmed
the base journal was absent and the base profile unchanged.

### External comparison

SRBMiner-MULTI 3.9.2 used GPU intensity 31, CPU disabled and the same
synthetic v3 zero-B header and target of one for two 62 s loopback jobs
bracketing two NEURO runs. Its one-minute displays were 106.37 and
107.01 TH/s. NEURO at commit 3ce5b31, 4096 columns, achieved 38.086
and 39.760 TH/s over the configured interval. Vendor rolling windows
and local counted work differ slightly in time accounting. Two additional
SRBMiner proofs captured using a finite target of 2^210 were accepted
independently by the official verifier with compact 0x1b040000.
The vendor's submitted dimensions differed substantially from NEURO's.
A one-minute displayed rate is insufficient to infer long-run pool payout.

## Release check

Windows v0.4.0-test.1-d578fad, executable SHA-256
876107a038d95f33ba153c5f2dbdd4dfcbf4257f7ca8d626c5b46ea2d8595f27,
passed ten Windows host tests and all ten captured proofs. Two separate
62 s jobs with --wide completed 93987 and 93880 attempts. The configured
rates were 52.087 and 52.027 TH/s. Wall rates including process overhead
were 49.889 and 51.867 TH/s. Relative to the two earlier SRBMiner
one-minute displays, the configured rate is about 49%. Parity is open.
The packaged start-wide.bat also submitted a real share over TLS which
the EU pool accepted. The successful session processed 173016 attempts
across two jobs with no rejects, stale shares or unanswered submissions.
Three previous short package runs had no finds.
