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

## Larger panels on one GPU

CUDA accepts 2048, 4096 and 8192 rows with exactly 8192 columns.
Each run still has a single A and a single Bt commitment. The new
dimensions require their own ledger. Leave the inference profile and
the default 1024 square profile unchanged. For 16384 columns and for
the three tall cases the grid assigns groups of eight adjacent CTAs
to a shared Bt panel, spanning 1024 rows of A per group. Shorter fields
keep the previous order. The CPU miner still rejects every large field.

On the same RTX 5080 Laptop GPU as above, a 14 s mirrored sweep with
16384 columns changed the rate from 31.474 and 32.298 to 50.715 and
45.831 TH/s. Applying that order also to 1024×8192 reduced the mean
from 48.793 to 46.018 in the same sweep. That change was discarded.
A second sweep of the full miner with the selected order fixed the
width at 8192 and varied height, using 14 s runs in ascending then
descending order. Configured rates include worker initialization.
Wall time includes process and connection overhead through exit.

| Rows | Completed attempts | Configured TH/s | Wall TH/s | Buffers MiB |
|---:|---|---|---|---:|
| 1024 | 21184, 19194 | 51.99, 47.11 | 48.58, 46.21 | 48.16 |
| 2048 | 10509, 9963 | 51.58, 48.90 | 50.94, 47.56 | 64.28 |
| 4096 | 5219, 5632 | 51.24, 55.29 | 50.29, 54.14 | 96.53 |
| 8192 | 2593, 2633 | 50.91, 51.70 | 50.10, 50.68 | 161.03 |

Buffer estimates exclude driver and context. Larger panels increase
the interval between opportunities to yield. For example, the mean
time per completed attempt over the configured interval changed from
0.66–0.73 ms at 1024 rows to 5.32–5.40 ms at 8192 rows. Actual pause
latency also depends on the controller, OS and job queue. The larger
cases stay opt-in. The short trials do not establish an overall win.

The Windows candidate built with CUDA 13.2 passed eleven host tests.
The independent verifier accepted two proofs per new height and two
each for 1024×16384 and 1024×8192. Each pair included one result after
explicit CUDA context reclamation. Local loopback jobs only.

Reproduce under the GPU lease, using fresh capture directories and the
pinned independent verifier. Use the same input header for all rates.

```sh
for rows in 1024 2048 4096 8192 8192 4096 2048 1024
do
  python -IB tools/bench_panel_rate.py --miner "$MINER" --seconds 14 --rows "$rows" --cols 8192
done
python -IB tools/test_miner_loopback.py --miner "$MINER" --backend cuda --rows 8192 --cols 8192 --reclaim --capture-dir "$NEW_DIR"
python -IB tools/test_miner_loopback.py --verify-dir "$NEW_DIR" --rows 8192 --cols 8192 --reference "$CHECKER"
```

## Series transitions and Windows waits

Every 64 attempts a fresh seed starts an independent zero-B series.
When the header key and shape are unchanged, reset the previously
mutated A rows and hash the union of the old and new dirty chunks.
Keep a fresh stamp. At attempt zero CUDA clears the resident signal
and receives the sole changed row. Rewinds to a later index and jumps
still load the entire signal. On a hit, the proof path reconstructs
and checks the complete matrices.

The grouped CUDA path publishes the new seed and its on-disk tail in
one atomic checkpoint. A late claim after a disconnect is reconciled
once both threads have stopped. The durable image may skip an unused
group on a crash before admission. Clean exits keep the exact live prefix.
ACK and intent transitions still replace a grouped checkpoint before
the following attempt gets a permit. The format is unchanged.

On Windows the worker selects blocking CUDA waits to avoid occupying
a full CPU core while the card works. In a separate pair of short trials
with grouped reservations, process CPU time per 14 s window fell from
13.92 and 13.25 s to 3.89 and 4.81 s. Configured rates were 52.46,
46.49 TH/s before and 50.36, 48.62 TH/s after. This is process CPU
time measured with GetProcessTimes. Total system power was not measured.

An A–B–B–A test compared ae3236a with all three changes applied
at 1024×8192. Over 23 s per run A completed 35173 and 33210 attempts
at 52.545 and 49.612 TH/s and used 22.812 and 22.391 CPU seconds.
B completed 37258 and 32864 attempts at 55.660 and 49.096 TH/s
and used 3.359 and 4.969 CPU seconds. The 2.5% rate difference is
within the run spread. CPU time fell by about 82%.

The Windows binary SHA-256 was
0d6bb6f13a71b05af1f0963c056b94f783d57b2224c854036b16ab54d95d775b.
All 66 GPU results on an easy local job, including attempts zero
and one of the second series, had distinct roots and passed the
independent verifier. Reproduce on a dedicated GPU with a fresh
capture directory. This loopback test does not contact a public pool.

```sh
python -IB tools/test_miner_loopback.py --miner "$MINER" --backend cuda --cols 8192 --wide --rollover --capture-dir "$NEW_DIR" --timeout 100
python -IB tools/test_miner_loopback.py --verify-dir "$NEW_DIR" --cols 8192 --reference "$CHECKER" --rollover
```

## Repeat on release v0.4.0-test.3-def0b07

The SRBMiner 3.9.2, NEURO, NEURO, SRBMiner order used four 62 s
loopback jobs with the same header and target of one, same single
5080 Laptop GPU and no tuning of power, clocks or Windows. One
preliminary vendor run timed out at the local connection deadline
before receiving work and provided no rate. Its retry and the final
vendor run displayed one-minute averages of 109.61 and 111.31 TH/s.
The packaged 1024×8192 worker completed 94779 and 92927 attempts.
Configured rates were 52.526 and 51.499 TH/s. Wall rates were 51.751
and 51.346 TH/s including process startup and exit. The two configured
means differ by a factor of 2.12. Vendor rolling window timing still
differs slightly from host counters.

## Four-row CUDA preparation

Each lookup now holds the uniform bytes from four adjacent rows. A
thread combines them with the same column indices, transposes the
resulting 4×4 byte matrix and adds the deltas without inter-byte carries.
The kernel uses 512 bytes of shared memory per block and no additional
persistent allocations. Short or misaligned inputs retain the scalar
implementation. Run `neuro_noise_probe --device 0 --tall --time` to
compare against the host donor, including a complete 8192-row signal
at attempt 63. Timing covers 64 resident 1024-row preparations.

GPU comparisons on the 5080 Laptop GPU matched all bytes of the
old implementation with five random signed input matrices per size
at 1024, 4096 and 8192 rows. The new implementation took 0.885,
0.915 and 0.953 ms for 64 preparations of 1024 rows in the probe.
Validation included the full host-computed transcript on the smaller
128² and 1024² fields and a byte comparison on 8192 rows.

Eight full loopback trials of 14 s with 8192 columns used this order.
B is def0b07. C adds the four-row CUDA kernel. Each sample below
divides actual completed MACs by the configured interval.

| Run | Rows | Attempts | TH/s |
|---|---:|---:|---:|
| B | 1024 | 21522 | 52.821 |
| C | 1024 | 22503 | 55.228 |
| C | 4096 | 5987 | 58.775 |
| B | 4096 | 5587 | 54.848 |
| B | 4096 | 5988 | 58.785 |
| C | 4096 | 5391 | 52.924 |
| C | 1024 | 22806 | 55.972 |
| B | 1024 | 20007 | 49.103 |

At 1024 rows the configured mean increased from 50.96 to 55.60 TH/s.
At 4096 rows these samples did not show a gain. The 1024-row case
remains the preferred standalone width-8192 launcher. The independent
verifier accepted 66 distinct proofs across a seed rollover at that
width and six more from explicit reclaim trials at the three heights
1024, 4096 and 8192. The Windows candidate executable hash is
66c381be06698a19db81a325d2f41c80faa0c2aa6364225cd246f08110d799b7.
