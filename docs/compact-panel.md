# Compact standalone scan

On the 5080 Laptop GPU the 1536×5120 panel has 480 blocks for 60 SMs.
The dense path uses a 40×12 grid. Since test.10 the compact worker uses
[bulk transfers](bulk-panels.md) with an 80×6 grid. It keeps the 8×16 tile, K=4096, rank 128, zero-B
and the 64-attempt signal sequence. Each attempt scans 61440 tiles,
or 32212254720 MACs. The row-first kernel has to cover all 12 block
rows. Rounding down to one stripe of eight would omit 512 rows.

| Allocation | 1024×8192 MiB | 1536×5120 MiB |
|---|---:|---:|
| Signal A and noisy A | 8 | 12 |
| Noisy Bt | 32 | 20 |
| Transcript | 8 | 7.5 |
| Uniform and pairs | 0.15625 | 0.21875 |
| Total excluding 32 bytes of indices | 48.15625 | 39.71875 |

The requested buffer sizes fall by 17.5%. CUDA allocation granularity,
contexts, Windows display memory and driver reservations are outside
this table. Both profiles reuse one panel in a [batch](batch-scan.md).
Host staging remains 32 KiB.

The table above describes the initial dense profile. Test.8 added
[packed signals](#packed-signal-in-test8). With 32 attempts in
[test.11](early-submit.md) the compact allocation is 33.96875 MiB plus
128 bytes of device indices. Pinned host staging is 128 KiB.

## Screening

One GPU, ordered 14 s samples with target one. Each column gives
the configured rate in TH/s. A separate local capture at the easier
target yielded two independently verified results per new field.

| Field | Forward | Reverse | Mean |
|---|---:|---:|---:|
| 1024×8192 | 60.336 | 62.064 | 61.200 |
| 1536×5120 | 64.979 | 66.081 | 65.530 |
| 2560×3072 | 62.602 | 63.302 | 62.952 |
| 3072×5120 | 64.351 | 65.161 | 64.756 |

Only the 1536×5120 option advanced to release testing. A separate
experiment initialized both signals with the byte 64 before random
row replacements. Two ordered pairs at 1536×5120 gave 63.426,
66.948, 64.114 and 65.702 TH/s over 24 s each (zero, 64, 64, zero).
The direction was inconsistent. Keep the ordinary zero-B profile
and its existing proof builder. The alternative stayed in local
test builds.

## Use and recovery

Close the existing worker. With the usual 1024² CUDA profile, run
`start-compact.bat` or `neuro-miner.exe --compact --batch`. The
override leaves the personal file untouched and appends `.compact1536`
to its journal path. An explicitly configured 1536×5120 profile uses
`--batch` and its own configured journal. Batch mode rejects an inference controller. From test.20, use the
[controlled compact launcher](controlled-compact.md) on a shared card
for one attempt at a time. For rollback, press Q, wait for exit and launch
the previous version with its previous profile and journal.

## Reproduction on a dedicated GPU

Run one worker at a time under a bounded supervisor and an exclusive
GPU lease. Use separate empty directories. The arithmetic probe can
run from a CUDA build tree. Proof verification can run on a different
host and uses the pinned official checker.

```sh
neuro_fullk_probe --device 0 --panel-rows 1536 --panel-cols 5120
python -IB tools/test_miner_loopback.py --miner "$MINER" --backend cuda --compact --batch --rollover --capture-dir "$DIR" --timeout 100
python -IB tools/test_miner_loopback.py --verify-dir "$DIR" --rows 1536 --cols 5120 --rollover --reference "$CHECKER"
python -IB tools/capture_panel_receipts.py --engine neuro --miner "$MINER" --sha256 "$NEURO_SHA" --compact --batch --seconds 62 --capture-dir "$SECOND_DIR"
python -IB tools/verify_panel_receipts.py --verify-dir "$SECOND_DIR" --compact --reference "$CHECKER"
```

## Windows build validation

The tested executable SHA-256 is
`2d182e025901de24d579b1de0f96c0ae08d420654a0e818d04af957cb4123dd7`.
The full on-device probe on the 5080 Laptop GPU agreed with the independent
CPU implementation on 7864320 final values and 1966080 transcript words.
The run with no final store also matched the entire transcript. All 66
distinct captures across the 64-attempt boundary passed the pinned
independent verifier. The CPU suite checked the actual non-power-of-two
commitment lengths, including transitions to new seeds. The Linux host
suite passed 25 tests and the Windows subset passed 13 tests.

On identical v3 loopback input and target one the same candidate completed
these 41 s trials. Measurements include preparation, durable search state,
GPU scans and downloads. No qualifying solutions were expected at this
target. Wall rates also include process startup and shutdown.

| Order | Field | Attempts | Elapsed s | Wall TH/s | Configured TH/s |
|---:|---|---:|---:|---:|---:|
| 1 | 1024×8192 | 75480 | 43.697 | 59.351 | 63.255 |
| 2 | 1536×5120 | 82409 | 41.320 | 64.245 | 64.746 |
| 3 | 1536×5120 | 86648 | 42.227 | 66.098 | 68.076 |
| 4 | 1024×8192 | 78792 | 42.110 | 64.291 | 66.031 |

The configured means were 64.64 and 66.41 TH/s (+2.7% compact).
Both adjacent pairs favored the smaller footprint. The difference
is small compared to run-to-run spread. Retain both profiles.

```sh
for opt in "--wide --cols 8192" "--compact" "--compact" "--wide --cols 8192"
do
  python -IB tools/bench_panel_rate.py --miner "$MINER" --seconds 41 --batch $opt
done
```

## Paired receipt trials on v0.4.0-test.7

On the same RTX 5080 Laptop GPU the four 62 s captures followed the
[earlier verification protocol](verified-receipts.md). Use the same
S1, N1, N2, S2 order, adding `--compact --batch` to both NEURO
captures and `--compact` to both NEURO verification commands. Keep
SRBMiner 3.9.2 at intensity 31 with CPU mining off. The local v3 job
used the same header and target 2^210. This time the secondary interval
of 12–62 s was selected before the trials. The timestamps, field
identities and checksums are in [compact-receipts.json](compact-receipts.json).

| Order | Engine | First receipt s | Verified | Distinct A roots | Final 50 s |
|---:|---|---:|---:|---:|---:|
| 1 | SRBMiner | 14.5239 | 69 | 46 | 69 |
| 2 | NEURO | 2.7106 | 59 | 59 | 51 |
| 3 | NEURO | 1.1276 | 48 | 48 | 41 |
| 4 | SRBMiner | 11.8891 | 65 | 42 | 64 |

All 241 solutions passed the independent verifier and were distinct
across the four captures, accounting for both matrix roots and the
selected rows and columns. Over 124 s per engine, NEURO returned
107 and SRBMiner returned 134. Over the final 100 s per engine the
counts were 92 and 133. At approximately 2^46 expected MACs per
receipt the latter imply 64.74 and 93.59 TH/s. These are noisy estimates
including proof overhead. Parity is still unproven.

A separate NVML sampler read device 0 at approximately 500 ms intervals
from the same host. The five columns below are arithmetic means for
12–62 s. The clock samples are from the SM and memory clock domains.
No clock or power settings changed. Sampling is asynchronous and
cannot attribute gaps or throttling to a specific kernel.

| Order | Samples | GPU % | SM MHz | Memory MHz | W | °C |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | 98 | 87.74 | 1653.54 | 8443.78 | 88.81 | 76.85 |
| 2 | 99 | 75.35 | 1450.53 | 8955.03 | 85.31 | 74.90 |
| 3 | 99 | 79.26 | 1505.44 | 9129.69 | 90.56 | 75.94 |
| 4 | 99 | 84.19 | 1654.52 | 8289.04 | 88.84 | 77.09 |

## Separate public pool trial

The packaged v0.4.0-test.7 launch via `start-compact.bat` used Kryptex
EU over TLS with a 118 s timer. It completed 239127 attempts and
14691962880 tiles on two jobs. The pool acknowledged the only
submission. No rejection, stale share or unresolved submission was
reported. The supervised process took 120.710 s including startup
and exit. Counted throughput was 65.28 TH/s for the timer or
63.81 TH/s for the process lifetime. One acceptance demonstrates
interoperability. It gives little information about payout variance.

## Packed signal in test.8

The [eight-series journal reservation](batch-scan.md#bounded-reservations-for-standalone-batches)
and packed signal were tested together. In the compact mode each
attempt appends one 4096-byte row to 64 available slots. A 1536-byte
map in the kernel arguments points at the latest write for each logical
row. Zeros in the map mean no reads. The CPU still commits the full
signal. On replay or a nonsequential restart, the worker gathers all
slots from the exact prefix. Ordinary dense GPU inputs and all other
shapes retain the old mapping.

That reduces the compact signal buffer from 6 MiB to 0.25 MiB. The
explicit resident allocation is now 33.96875 MiB plus 32 bytes, down
14.5% from test.7 or 29.5% from wide batch. This excludes the context,
driver and internal kernel parameter storage.

On Windows the probe below agreed on all 68161536 bytes, including
the compact profile at indices 0, 7 and 63, a repeated logical row
and poisoned unused slots. It also checked that slot 65 is rejected.
The independent proof checker verified 66 of 66 receipts across a
series rollover at each of 1536×5120 and 1024×8192. The 25 Linux and
13 Windows host checks passed. CPU replays passed all 19 pool and
15 recovery scenarios with 45 independent proof checks.

```sh
neuro_noise_probe --device 0 --compact --tall --time
for exe in "$TEST7" "$TEST8" "$TEST8" "$TEST7"
do
  python -IB tools/bench_panel_rate.py --miner "$exe" --compact --batch --seconds 33
done
```

| Order | Build | Attempts | Elapsed s | Wall TH/s | Configured TH/s |
|---:|---|---:|---:|---:|---:|
| 1 | test.7 | 68472 | 35.692 | 61.796 | 66.838 |
| 2 | test.8 | 69576 | 33.256 | 67.393 | 67.915 |
| 3 | test.8 | 70472 | 33.272 | 68.228 | 68.790 |
| 4 | test.7 | 67584 | 33.315 | 65.346 | 65.971 |

Mean rates over the configured interval rose from 66.40 to 68.35 TH/s
(+2.9%). The wall rate for the first run includes extra startup time.
The sample is small and cannot separate contributions from the two
changes. The tested Windows executable has SHA-256
`aa49e43395448e88896fcc9e48b60ad8f5717dd99f41549f30393ea8ebe645bb`.

A separate 62 s local v3 capture at target 2^210 produced 52 distinct
receipts, including 42 in the final 50 s. The first arrived at 0.3207 s
and the last at 61.7909 s. All 52 passed the independent checker.
This is a regression check outside the paired comparison.

The test.8 package then ran via `start-compact.bat` on Kryptex EU over
TLS. In a separate 118 s trial on three jobs, it completed 243464
attempts or 14958428160 tiles. The pool accepted one of one submissions.
There were no rejected, stale or unresolved shares. That gives 66.46 TH/s
by timer or 64.93 TH/s over the 120.775 s process lifetime. CPU compilation
of an unrelated GPU probe overlapped part of this interoperability check.

## Reconstructing the compact signal

Run `neuro_attempt_cuda_bench --compact-reload` on device 0 with the GPU
reserved. This opt-in regression probe tests the same sparse upload path
used on replay. The first run compared ten complete transcripts to the
dense input prepared by the CPU and multiplied by the same GPU kernel.
All 19660800 words matched. This includes a real collision on row 638,
two CUDA context resets, a one-row input after reset, an empty repeat
after reset, an out-of-order jump, a rewind and a new seed.
The separate full-K probe above checks multiplication against the CPU.

## Device arithmetic diagnostic

Separate CUDA event measurements on a 60-SM RTX 5080 Laptop GPU used
fixed 1536×5120 input, K=4096, with a triangular distribution of signed
bytes from differences of uniform six-bit samples. Each timing group
covered 192 launches. Discard the first 1.5 s of each 7 s trial. NVML
was sampled about every 125 ms in the remaining interval. The control
reuses register operands for every K32 step and only writes one XOR at
the end. It skips required data movement and intermediate results.
It cannot mine, generate proofs, or be used as evidence of parity.

| Order | Work | TeraMAC/s | GPU % | SM MHz | W |
|---:|---|---:|---:|---:|---:|
| 1 | Matrix and transcript | 74.54 | 99.44 | 1381 | 81.69 |
| 2 | Repeated register operands | 120.90 | 98.91 | 2009 | 88.39 |
| 3 | Repeated register operands | 116.97 | 99.00 | 1928 | 84.91 |
| 4 | Matrix and transcript | 83.38 | 99.09 | 1533 | 89.05 |

At similar utilization the SM clock changed substantially. Different
inputs, instruction mixes and power behavior prevent attributing the
entire gap to one cause. The matrix-only samples also omit preparation,
the jackpot scan and any host work. Their mean of 78.96 TeraMAC/s
suggests that hiding host overhead alone is unlikely to close the gap.

A separate forward/reverse screen compared four template instantiations
of `fullk_kernel_lane<Rows,Cols,Group,false>` on this same field. Use
grid (5120/Cols, 1536/Rows), Rows×Cols/128 threads, null final C and
5.5 s per variant including 1.5 s warmup. All 1966080 transcript words
agreed for each alternative. Only the block shape and register staging
group changed.

| Rows | Cols | Group | Forward TeraMAC/s | Reverse TeraMAC/s |
|---:|---:|---:|---:|---:|
| 128 | 128 | 2 | 75.70 | 81.55 |
| 128 | 256 | 2 | 79.93 | 78.31 |
| 256 | 128 | 2 | 78.79 | 80.62 |
| 128 | 256 | 1 | 80.35 | 79.11 |

The larger blocks reduce repeated input reads, but no variant beat the
current choice in both directions. Keep the release kernel unchanged.
