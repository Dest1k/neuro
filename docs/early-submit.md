# Verified share delivery on the RTX 5080 Laptop GPU

Test.11, Windows x64, CUDA SM120. Compare test.10 SHA-256
`156adebf107e5d053b03d15d8a4e9e0e624ea72ab7238006468713a0fb5c8ce8` with
`5ad0f09d3cef67cb41e17a4710a69d9e2b40899609c8a9ac26b504a5e79306d5`.
The field, journal format, difficulty, full GPU replay and independent
proof verification are unchanged. Only the standalone compact mode
increases from 8 to 32 slots. Wide retains 8 and sharing with inference
still requires the ordinary controlled mode.

## Measurements that motivated the change

A separate instrumented build timed the old code with a steady host clock.
In a 66-hit compact job, median per-hit time was 15.12 ms materializing
matrices, 23.26 ms validating the prepared signals, 3.97 ms on the
arithmetic callback, 0.89 ms on the scalar oracle, 1.39 ms in the Rust
builder and 2.68 ms on final verification. The arithmetic callback includes
CUDA submission, synchronization and the winning transcript download.
These are host intervals. In a separate 10 s target-one screen the median
group of eight took 3.476 ms, including 3.172 ms inside synchronization.
The latter includes GPU work in flight. It is not GPU idle time.

## Production behavior

* Validate the scan length and every tile index before publishing any
  prefix. Each hit still replays the original attempt and must reproduce
  the winning tile. Publish each verified result in order while checking
  later candidates. A replay error drains earlier verified shares.
  Exceptions from publication propagate without retrying a ledger slot.
* Check the current signal and Bt identities, absolute rows, attempt,
  commitments, noise seeds and changed row history under the existing
  mutex. On a hit, keep the full 6 MiB signal A for the proof. Only the
  16×16 reference panel needs noisy row data, 128 KiB total. The oracle
  checks all 32 words at the original 8×16 tile coordinates.
* The narrow builder only accepts an implicit zero Bt. Its independent
  digest of the zero string is keyed by job key and length and never
  sourced from an offered root. It recomputes the A range and commitment,
  the header-derived key, both seed bindings and compares both roots.
  Dense callers still supply and validate the entire explicit Bt.
  The same Rust builder, structural preflight and official verification
  are required before publication. Socket intent is durable before send.
* The compact index array grows by 96 bytes on the GPU. Pinned host
  staging increases by 96 KiB. No changes to controllers or pool settings.
  A network read in progress can still delay a send
  by the configured timeout, normally 50 ms.

## Reproduction

Use an exclusive lease, one GPU process tree at a time and a new directory
for each invocation. Run test.10, test.11, test.11, test.10 and then the
reverse order of builds. Use the same new loopback tool with both miners.

```sh
python -IB tools/test_miner_loopback.py --miner "$MINER" --backend cuda --device 0 --compact --batch --rollover --capture-dir "$DIR" --timeout 100
python -IB tools/test_miner_loopback.py --verify-dir "$DIR" --rows 1536 --cols 5120 --rollover --reference "$CHECKER"
```

The first command reports `receipt_ms`, a monotonic timestamp series
relative to job notification. It records parsed submissions before decoding
their proof bytes. The offline checker rebuilds proof metadata only.
Each trial forces all 66 attempts to produce a submission, including the
first two of a new seed. Intervals include work on the loopback host.
They do not measure latency on a public endpoint.

| Order | Test | First ms | Last ms | Longest gap ms | Gaps over 100 ms |
|---:|---|---:|---:|---:|---:|
| 1 | 10 | 568.022 | 3696.41 | 377.22 | 11 |
| 2 | 11 | 311.213 | 1417.548 | 69.525 | 0 |
| 3 | 11 | 368.599 | 1577.914 | 70.002 | 0 |
| 4 | 10 | 753.92 | 4585.727 | 692.786 | 10 |
| 5 | 11 | 311.612 | 1412.778 | 68.652 | 0 |
| 6 | 10 | 814.091 | 4257.807 | 443.594 | 11 |
| 7 | 10 | 748.73 | 4017.087 | 560.476 | 12 |
| 8 | 11 | 315.028 | 1503.101 | 67.931 | 0 |

Mean time from notification to the first submission fell from 721.19
to 326.61 ms (54.7%). The mean time to the last fell from 4139.26 to
1477.84 ms (64.3%). Independent rollover captures passed all 66 checks
on both compact and wide. The normal 1024² and wide nonbatch reclaim
tests also passed. The host suite passed 25 Linux and 13 Windows tests,
103 Python tests, 19 pool and 15 recovery scenarios. Regression tests
hold the second replay while completing the first ACK, inspect persisted
intent before and after the ACK, inject a later replay error and reject
a malformed last index before submitting any part of the batch.

## Isolating the changes

The intermediate worker 0da1cfa used the same eight-slot groups as
test.10. On the same laptop the mean time to first submission fell
from 672.62 to 255.19 ms and the last from 3791.55 to 1399.02 ms in
eight interleaved runs. At target one the two builds averaged 71.38
and 71.18 TH/s in four 31 s runs. The new proof path speeds up hit processing.
The matrix kernel and the miss path remain unchanged.

The original 32-slot trial delayed submissions by seconds. See
[the prior experiment](bulk-panels.md#why-test10-kept-eight-attempts).
With early delivery, the 8, 32, 32, 8 experiment gave first submission
times of 317.427, 316.826, 240.653 and 376.825 ms, with longest gaps of
74.264, 71.032, 70.625 and 68.845 ms. In that screen the 32-slot build
had SHA-256 `c597220431f86a866cf1961e5dfb9b8098a95e1a8f265445969db95886d1f9dc`.
The corresponding four 30 s target-one rates were 70.970, 71.812,
72.121 and 69.819 TH/s. The final executable restricts larger groups
to compact, checks the shape-specific limit before enqueueing and
allocates staging based on that limit. The group stops at the series
boundary, available result slots or remaining attempt limit. Job
replacement or cancellation may abandon more reserved slots than
with eight. The maximum crash reservation remains 512 attempts.

## Worker rate

Use `tools/bench_panel_rate.py --miner "$MINER" --device 0 --compact --batch --seconds 32`
with the same GPU lease in the order shown. Every invocation uses a fresh
ledger and the same v3 local job with target one. Work counts each
1536×5120×4096 attempt once and excludes replays.

| Order | Test | Timer s | Attempts | Elapsed s | Wall TH/s | Timer TH/s |
|---:|---|---:|---:|---:|---:|---:|
| 1 | 10 | 32 | 71896 | 34.724 | 66.696 | 72.373 |
| 2 | 11 | 32 | 71968 | 32.246 | 71.894 | 72.445 |
| 3 | 11 | 32 | 72576 | 32.250 | 72.491 | 73.057 |
| 4 | 10 | 32 | 71608 | 32.365 | 71.271 | 72.083 |

The two builds averaged 72.23 and 72.75 TH/s over the configured
intervals (+0.72%). Including process startup and exit, rates were
68.90 and 72.19 TH/s. A longer cold start in the first
run affects the latter comparison. Both adjacent comparisons favored
test.11, with the first difference below 0.11%. Clock drift and trial
length preclude a precise throughput gain. The reliable benefit in
these tests is lower delivery latency under frequent hits.

## Same-target comparison with SRBMiner

Executable e1ab394 and SRBMiner-MULTI 3.9.2, intensity 31 with CPU disabled,
each ran twice on the same laptop. Follow the [capture procedure](verified-receipts.md)
using `--compact --batch` for NEURO and `--compact` for verification of
its two captures. All four jobs used the same v3 local header, target
2^210, a 62 s deadline starting at notification and a fixed 12 s exclusion
for a second comparison. Power and clock policies were unchanged.
Each result must match the miner's geometry and pass the pinned verifier.
Use both roots and selected tiles to detect duplicates. The two miners
use different panel and tile shapes.

| Order | Miner | First s | Verified | Last 50 s | Activity % | SM MHz | W |
|---:|---|---:|---:|---:|---:|---:|---:|
| 1 | SRBMiner | 12.127 | 63 | 63 | 89.51 | 1666 | 88.64 |
| 2 | NEURO | 0.946 | 57 | 44 | 83.39 | 1501 | 88.23 |
| 3 | NEURO | 0.818 | 53 | 41 | 85.12 | 1531 | 90.50 |
| 4 | SRBMiner | 13.341 | 75 | 75 | 87.05 | 1615 | 92.92 |

[Receipt times and telemetry](early-submit-receipts.json) cover 248
independently verified distinct solutions. Activity, SM clock and power
are means of 99 NVML samples per trial during the final 50 seconds.
The full intervals yielded 110 versus 138 solutions. Trimming both
sides yielded 85 versus 138, a 38.4% deficit in that sample. The first
SRBMiner result arrived after 12 s in both trials. Trimming does not
guarantee steady state. Different solution sizes, clock drift and a
small number of random hits limit precision. The previous trial yielded
88 versus 122 in the trimmed windows. Both show a gap. The difference
between those ratios alone cannot establish a change in relative speed.

## Live pool check

On the same laptop, launch the release's `start-compact.bat` with the
owner's local Kryptex EU Pearl profile and `NEURO_MAX_SECONDS=118`.
The compact geometry was 1536×5120. Each attempt accounts for 61,440
tiles of 524,288 MACs. The table uses the same MAC convention as the
worker measurements above.

| Trial | Jobs | Attempts | Tiles | Found | Sent | Accepted | Rejected | Stale | Lost | Timer TH/s |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 4 | 267008 | 16404971520 | 2 | 2 | 2 | 0 | 0 | 0 | 72.889 |

The process exited normally after 120.701 s including startup and shutdown
(71.258 TH/s). The GPU lease was restored. Two acceptances confirm pool
interoperability for this build. This short run cannot establish sustained
pool earnings or parity with SRBMiner. The local comparison above uses a
separate test target and independent verifier.

The [follow-up screens](compact-screening.md) cover block sizes,
prefetching, concurrent scans and sensitivity to the startup cutoff.
