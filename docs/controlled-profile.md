# Compact Pearl v3 screening on 2026-12-17

The reference build for this screen is `9f9d310`. All hardware observations
below use one Windows RTX 5080 Laptop GPU, 60 SM, driver 617.14, with the
owner's unchanged clocks and power settings. The lease was returned after
every launch group. These are isolated loopback and kernel experiments.
They do not qualify a pool release, a co-resident model or a four-card drain.

## Standalone from job arrival

One scheduled mirror pair of eight fresh processes. S is SRBMiner 3.9.2
and N is standalone NEURO compact with batch and progress. NVML index 0
maps by PCI to SRB ID 1. ID 0 in SRB's list belongs to another device.
Match physical identity, binary hashes and the exact job within each quartet.
Change the last four bytes of the synthetic 76-byte header to little-endian
23301 then 23302. Use `0x1b040000`, v3, the same target in both miners.
Each solution is independently checked with the pinned reference and
deduplicated across the entire sample. The 415 in-window proofs passed with
zero duplicates. Private raw frames are excluded from this repository.

| Order | Seconds from job | Counts in order | N | S | N/S |
|---|---|---|---:|---:|---:|
| SNNS | [0,45) | 38, 51, 55, 54 | 106 | 92 | 1.152 |
| NSSN | [0,45) | 51, 62, 53, 51 | 102 | 115 | 0.887 |
| Both | 180 s each | | 208 | 207 | 1.005 |
| SNNS | [10,45) | 38, 35, 42, 52 | 77 | 90 | 0.856 |
| NSSN | [10,45) | 39, 62, 53, 29 | 68 | 115 | 0.591 |
| Both | 140 s each | | 145 | 205 | 0.707 |

The first S solution arrived at 9.57–12.13 s, the first N solution at
0.32–1.67 s. This measures receipt latency including chance. The 10 s cut
is a sensitivity check. Startup may still affect this slice. The point estimate
depends strongly on launch cost. The two slices overlap. Neither constitutes
a second pair. Both 95% paired Fieller confidence sets are unbounded
`[0,+inf)`. The sample falls short of eight review pairs and cannot support
a parity or regression decision. Keep test.20 and the test.21 pool observation
separate. Do not select the better slice after seeing the results.

On N the first and last progress points inside [10,45) give 78.970,
79.576, 78.270 and 81.237 TMAC/s. The aggregate is 79.512 TMAC/s,
344,928 completed attempts and about 1.101 J/TMAC. One counted tile is
128 × 4096 MAC. SRB uses a different geometry and provides no comparable
independent completion counter. Only the solution rate compares the miners.

NVML board power was sampled about every 200 ms. Clip the linearly
interpolated trapezoids to each time window, rejecting missing edges
and sample gaps above 650 ms. N used about 75.06 J/verified solution
over four full windows. S had three covered windows at 65.34 J/solution
in aggregate. The S0 sampler failed and the subsequent sampler recorded
transient errors while continuing collection. S0 proofs are retained.
Only the second quartet has full paired coverage. N consumed about
77.31 J/solution and S 64.98 in that quartet alone. One quartet is too
small for an energy verdict. The `watts_hot` field covers [10,45),
while `J_hot` is clipped to the actual progress interval. Board sensors
also lag short bursts. No hardware throttle or profiler counters were
collected. See [window observations](controlled-profile-energy.json).

## Controlled at 1000 per mille

Use `--inference-state` with one live full-grant writer and no batch.
`--attempt-timing` requires CUDA, progress and drain events. NSTEP1 groups
miss/hit, first in a 64-attempt series and event-marked/unmarked attempts
separately. Skip the first 256, sample one stream every 61 attempts, and
keep the existing synchronizations. Host callback time covers submission
through return. Completion-to-next-submission includes subsequent CPU work.
It overlaps the other categories.

Four 16 s runs at target one with 4 s warmup, off/on/on/off, produced
67.951, 66.051, 66.610 and 65.908 TMAC/s respectively. Combined rates
were 66.930 off and 66.331 on. Power ranged from 97 to 101 W. Comparing
against the earlier 83 W run cannot establish an improvement.

| Mean interval, ordinary misses | Microseconds |
|---|---:|
| Grant wait | 0.09 |
| Claim and reserve | 1.43–1.46 |
| CPU prepare | 13.35–13.37 |
| Fresh admission | 31.39–31.87 |
| Compute callback without stream events | 410.24–410.57 |
| Postcheck and finish | 1.72–1.78 |
| Completion to next submission | 72.91–73.16 |

Every 64 attempts the reserve and prepare means rise to 1300–1311 and
270–278 µs. Marked ordinary misses averaged 17.7–17.9 µs for uploads/noise,
285.6–286.3 for multiply and transcript, 15.5–15.6 for scan and 76.0–76.8
for index readback. With events the callback reached 506–507 µs. A marker
after a pageable copy can include host scheduling. Never subtract these
stream intervals from an unmarked wall measurement.

A separate controlled run at the proof target with diagnostic events gave
38/38 unique verified local receipts in 32 s. The worker's 41 local ACKs
include the closeout tail. Among 39 unmarked hits, postcheck averaged
9.34 ms, finish 1.26 ms, and the gap to next submission 13.62 ms. Two
sampled hits are insufficient for a readback tail estimate. These costs
matter for control acknowledgments even after the GPU stream finishes.
Do not infer a worst-case release from the prior miss-only drain test.

## Single-attempt readback experiment

Hypothesis P was that pinning the four-byte jackpot destination could
overlap driver work without another in-flight attempt. Keep the existing
synchronization and check every error before reading the destination.
In a separate build, reserve the full batch staging size for controlled
compact only. Read the result at offset `32 * 4096` using memcpy after
the successful stream sync. H2D, admission, seeds and proof handling
remain unchanged. For reproduction, apply only the
[experimental patch](../tools/experiments/compact23/pinned-index.patch)
with `git apply --unidiff-zero` in an isolated checkout of `9f9d310`.
The P executable SHA-256 was
`b0001b3d01754af111ca7606494e517920b3a0ce064867a9bc1cabd27519ae91`.

On one fixed target-one loopback job use two orders, BGPPGB and BPGGPB.
B is standalone batch, G is the regular gated worker with a live 1000‰
heartbeat, P the pinned variant. All used 16 s, 4 s warmup, progress
enabled and stream diagnostics off. The G/P comparisons are mirrored.
B brackets each block and is a scale estimate, without a randomized
position. No clock or power lock. Arithmetic rates use completed tiles
between the first and last steady progress observations.

| Mode | Block 1 TMAC/s | Block 2 TMAC/s | Aggregate TMAC/s | Approx. J/TMAC | mJ/attempt |
|---|---|---|---:|---:|---:|
| B | 83.003, 81.900 | 79.076, 81.595 | 81.391 | 1.107 | 35.66 |
| G | 58.072, 61.072 | 53.998, 57.630 | 57.693 | 1.547 | 49.85 |
| P | 56.860, 57.109 | 51.893, 58.663 | 56.132 | 1.549 | 49.90 |

G/B was 70.88%. P/G was 97.30%. P had no repeatable benefit in either
block and does not advance to worker qualification. Only a separate
private build used this change. Retain the regular controlled path.
[Per-run figures](controlled-profile-rates.json) include full-attempt
counts, whole-run sensor spans and clock variation. Energy is the
trapezoid over the roughly 16 s sensor span divided by all completed
work in the process, including startup. Endpoints differ slightly from
the worker clock. Reject the reported total-energy counter deltas.
The first B run reported 13,074 J versus 1,400 J integrated board power
in 16.0 s. The counter readings are retained only for audit.

Next controlled experiment should separate host submission, blocking
copy and stream wait with host timestamps alone. Measure the fresh
admission read in the same blocks. If submission dominates, test a
single-attempt graph with stable inputs and recheck admission before
launch. Preserve one outstanding attempt, seed changes, replay and
explicit error handling. Do not retain a stale grant across file
replacement or move the 32-attempt batch into the controlled path.

## Isolated architecture probes

Budget for this first screen was two deferred XOR schedules and one
signed-basis Bt decoder. The control was the unchanged 128×128 packed
kernel. Any byte mismatch or a consistent time loss against control
disqualifies the variant. No experimental kernel was linked into the
miner. All four intervals per experiment rejected the proposed schedules.

| Candidate | Throughput / control, four intervals | Combined | Registers | ptxas spill stores / loads, bytes |
|---|---|---:|---:|---:|
| Packed control | 1, 1, 1, 1 | 1 | 166 | 0 / 0 |
| XOR two chains | .589, .598, .597, .593 | .594 | 168 | 208 / 216 |
| XOR four chains | .773, .784, .780, .784 | .780 | 168 | 204 / 168 |
| Reconstructed Bt | .475, .470, .474, .470 | .472 | 168 | 160 / 164 |

All reported 32,784 shared bytes and a theoretical three resident CTAs
per SM. Before modification 51 of 63 three-input XOR instructions in
the control SASS already occurred between the first and last of 128 IMMA
instructions. Deferring the reduction to the next K32 before each update
increased register pressure. The new SASS had local traffic for both
variants and a separate final reduction. Static instruction counts are
not dynamic execution counts. The five input patterns included zero,
extrema, signed bytes and two noise seeds. Compare all 1,966,080 transcript
words with and without C, plus all 7,864,320 C entries when enabled.
Four scalar CPU tiles span all 32 boundaries on every pattern. One
warmup cycle precedes four intervals of three cycles with all six
permutations, 128 launches per visit.

The Bt fixture captures the real CPU donor's uniform row after fusion.
Its two synthetic headers differ from those used for the proof comparison.
Six cases cover next A, changed header, eviction, changed stamp and
reload. Each CPU reconstruction matched 125,829,120 bytes. The biased
packed subtraction also passed. Naive packed subtraction produced
4,557,565 erroneous words on H0. The GPU version uses signed per-byte
subtraction from a shared 16 KiB basis per CTA. It reduces the global
representation from 20,971,520 to 663,552 bytes. The audit specialization
returned every byte of the fragments consumed by the MMA path. Four
cases including H0/H1/H0, signed extrema and a reload compared the entire
C and transcript as above. The timed specialization omitted the audit.
It had 704 static PRMT instructions and shared gather costs. Per interval
the sign-correct reconstruction ran at less than half of control speed
even before including host repacking. Use a warmup cycle then four
intervals of three ABBA/BAAB cycles, 64 launches per visit.

[Interval data](controlled-profile-kernels.json) uses CUDA events and
host-aligned NVML samples covering all variants in each interval. Mixed
clocks only give a rough MAC/SM/cycle estimate. They can overestimate
the arithmetic ceiling. The sensors cannot allocate joules to individual
short visits. Real seed transitions inside the worker, multiple jackpot
hits, minimum-index replay and proof checks would be required before
promoting any alternate kernel. The losses ruled them out at screening.
These isolated timing results establish no gain on a PRO 6000.

## Reproduction and rollback

Prepare proof support and the independent checker as described in
[proof.md](proof.md). Work in a fresh build directory. Use the GPU lease
and the exact restore procedure in [gpu-miner-handoff.md](gpu-miner-handoff.md)
for each hardware test. Run CPU-only fixture preparation on Linux. Use a
fresh directory on the test host for the generated sources and four
`compact-bt*.bin` / `compact-bt*.raw` fixtures. Verify the fixture digests.
These commands assume a prepared build and an already leased GPU.

```sh
bash tools/experiments/compact23/fixtures.sh build/libneuro_blake3.a build/screen23
cd build/screen23
nvcc -O3 -std=c++17 -arch=sm_120 -Xptxas=-v xor23.cu -o xor23.exe
nvcc -O3 -std=c++17 -arch=sm_120 -Xptxas=-v bt23.cu -o bt23.exe
cuobjdump --dump-sass xor23.exe > xor23.sass
cuobjdump --dump-sass bt23.exe > bt23.sass
./xor23.exe 0 128 3
./bt23.exe . 0 64 3
```

For completed-work measurements invoke the following with the appropriate
worker as `$N`. The third command is diagnostic only.

```sh
python tools/bench_panel_rate.py --miner "$N" --compact --batch --seconds 16 --warmup 4
python tools/bench_panel_rate.py --miner "$N" --compact --controlled --seconds 16 --warmup 4
python tools/bench_panel_rate.py --miner "$N" --compact --controlled --seconds 16 --warmup 4 --attempt-timing
```

Use `tools/capture_panel_receipts.py` with `--seconds 45 --device 0`,
a fresh `--capture-dir`, `--header-hex`, `--miner` and `--sha256`. Pass
`--engine srb --srb-id 1` only when the SRB listing maps ID 1 to that GPU.
For NEURO use `--engine neuro --compact --batch --progress`. For the 32 s
controlled proof diagnostic use `--compact --controlled --attempt-timing`
with header suffix 23300 and no batch. The loopback peer only acknowledges
frames. On Linux supply the independent checker and all eight capture
directories in chronological order. The archived [verifier report](controlled-profile-receipts.json)
allows offline recalculation of both slices without rerunning the GPU.
It retains solution digests and nanosecond offsets, without account data
or raw proof bodies. Rechecking the proofs themselves requires the original
private captures.

```sh
python3 -IB tools/verify_panel_receipts.py --compact --reference "$CHECKER" \
  --verify-dir "$D/0" --verify-dir "$D/1" --verify-dir "$D/2" --verify-dir "$D/3" \
  --verify-dir "$D/4" --verify-dir "$D/5" --verify-dir "$D/6" --verify-dir "$D/7"
python3 -IB tools/paired_panel_stats.py --planned-pairs 1 < docs/controlled-profile-receipts.json
python3 -IB tools/paired_panel_stats.py --planned-pairs 1 --start-ns 10000000000 < docs/controlled-profile-receipts.json
```

Keep `v0.4.0-test.21` (`5b6a545`) as the dedicated-GPU fallback.
No installed launcher, live profile, journal or inference service was changed.
Return to that package with its original profile and journal only after
the previous worker has exited. Never reset a consumed prefix. No shared
GPU release is recommended. A new authorized TP4 window is still required
for p95/p99 TTFT, ITL, token throughput, stop/return latency and useful
verified work per hour under equal load.
