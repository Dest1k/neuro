# Standalone CUDA batch scan

Use `start-batch.bat` with the usual 1024² CUDA profile. It runs
`neuro-miner.exe --wide --batch`. An explicit 1024×8192 profile also
accepts `--batch` directly. Use one process and the same journal as
the corresponding non-batched run. Do not mix workers on one journal.
Closing the program and starting the matching non-batched version resumes
the same search. CPU, inference control and context reclamation reject
the batch option before opening a CUDA context, network or journal.

The worker makes a reservation for each index before any launch. Groups
have at most eight entries for wide or 32 for compact and fit within
one series, the remaining attempt
bound and free result queue slots. No second host worker is involved.
One stream updates each changed row, prepares A, multiplies and scans the
entire panel before overwriting it. The device index array uses 32 bytes
for wide and 128 bytes for compact. Host row staging uses 32 or 128 KiB
respectively. The matrices and transcript are reused across the entire group.
Since [test.11](early-submit.md) verified results can be sent while the
rest of the same group is undergoing proof verification.

Only a hit needs its full transcript. Rebuild the exact attempt from
its seed and prefix, check both noise identities and the bound, then
replay it and require the same first qualifying tile. As before, compare
all 32 milestone words against the scalar oracle and verify the proof
before offering the share to the network. A replay earns no extra
attempts or hashes. Pending verified finds drain on a clean stop.
Stop, suspend, or job replacement can cancel unverified candidates and
reserved but unlaunched indices. Cancellation adds no work to counters.
An interrupted group may skip the reserved tail on recovery. Errors
in an in-flight CUDA scan remain fatal across a change of job.

## Measurements on the RTX 5080 Laptop GPU

Preliminary Windows candidate SHA-256
`ca656772ac0477a9327bf8f65b1223095759e0478552230e962e49f3f75fedf7`.
Each sample used a local v3 job with target one and a fresh journal.
The clock and power policy stayed unchanged. Wall time includes startup
and exit. The other rate divides completed work by the configured 26 s.

| Order | Group | Attempts | Wall s | Wall TH/s | Configured TH/s |
|---:|---|---:|---:|---:|---:|
| 1 | Single | 42514 | 28.664 | 50.96 | 56.18 |
| 2 | Batch | 47960 | 26.263 | 62.75 | 63.38 |
| 3 | Batch | 44816 | 26.210 | 58.75 | 59.23 |
| 4 | Single | 38516 | 27.239 | 48.59 | 50.90 |

Configured means rose from 53.54 to 61.30 TH/s (+14.5%). Both
comparisons favored batching. The gap to SRBMiner remains open.
A separate all-hits job produced 66 distinct proofs, including
the last two attempts after the first 64-attempt series. All passed
the pinned upstream verifier. See [the verification method](verified-receipts.md).

A fused GPU prototype stored a rolling 16-word message instead of
writing the transcript. All 159744 messages and digests agreed with
the separate kernels in a microbenchmark. At 8192 columns the fused
version ran slower than the existing row-first implementation on all
four measured passes. Removing the 64-byte per-thread stack allocation
still gave slower results in three of four passes. Keep the two kernels
separate. No inference tests used the batch option.

## Reproduction on a dedicated single GPU

Use the usual owner GPU lease and a bounded process tree. Use an
empty capture directory. The offline checker may run on another host.

```sh
for opt in "" "--batch" "--batch" ""
do
  python -IB tools/bench_panel_rate.py --miner "$MINER" --seconds 26 --wide --cols 8192 $opt
done
python -IB tools/test_miner_loopback.py --miner "$MINER" --backend cuda --wide --cols 8192 --batch --rollover --capture-dir "$DIR" --timeout 100
python -IB tools/test_miner_loopback.py --verify-dir "$DIR" --cols 8192 --rollover --reference "$CHECKER"
python -IB tools/capture_panel_receipts.py --engine neuro --miner "$MINER" --sha256 "$NEURO_SHA" --batch --seconds 62 --capture-dir "$SECOND_DIR"
python -IB tools/verify_panel_receipts.py --verify-dir "$SECOND_DIR" --reference "$CHECKER"
```

## Pre-release regression checks

The second executable
`05d7c595cf3d0773c0bed3d37fdfe7038ed103a6d6552c0ade0405d3e399963d`
produced 49/49 independently verified unique solutions in a separate
62 s run at target 2^210, with 43 submissions after the first 12 s.
The first arrived at 2.5318 s and the last at 60.8481 s. The same
executable passed the 66-proof rollover plus two non-batched reclaim
checks at each of 1024 and 8192 columns.

The release candidate adds a bounded last-ACK wait when the compute
worker hits its attempt cap without a console, protects asynchronous
uploads during exception unwinding, applies pause admission to standalone
transcript rescans, and preserves earlier verified results on a later
exception. Its Windows executable SHA-256 is
`695e7d29e1adf3f93c88fbbe25e077da9f87b357d1d28400841a4d0498af4ead`. Host
tests passed on Linux (25) and Windows (13). The unchanged pool and
recovery scenarios passed 19 and 15 cases with 45 verified proofs.
The final candidate repeated the 66-proof series boundary test and
both non-batched reclaim checks. All 70 results passed the independent verifier.

## Packaged EU trial

On the same RTX 5080 Laptop GPU the checked 25-file Windows release
`v0.4.0-test.6-b0fe59f` ran via `start-batch.bat` on Kryptex EU
with its existing private profile and TLS. Three jobs produced 212048
completed attempts and 13896777728 tiles. Both finds were submitted
and accepted. There were no rejected, stale or unanswered shares.
With the configured 118 s timer this is 61.745 TH/s. With startup
and exit included, 120.738 s gives 60.345 TH/s. The worker exited
normally and the GPU lease restored the original stopped state.
This verifies pool interoperability. The two shares do not measure
an advantage over another miner or establish long-run payout.

## Bounded reservations for standalone batches

The Windows diagnostic build of [test.7](compact-panel.md) measured
two 19 s runs with a hard local target. The following averages use
the host steady clock after the first 25 batches. A separate set of
CUDA events sampled one batch in 19 in that process. The device timings
include sampling overhead. Host and GPU intervals overlap.

| Run | First claim per 64, µs | Other claims, µs | GPU row upload, µs | GPU noise, µs | Matrix and transcript, µs | GPU search, µs |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | 1362.72 | 1.69 | 9.28 | 27.39 | 389.87 | 17.57 |
| 2 | 2122.55 | 2.84 | 9.27 | 26.89 | 383.17 | 17.13 |

A new standalone batch job can now reserve a window of eight series.
The disk checkpoint marks the first group as consumed and advances
the two next-series counters by up to seven more. Neither future seeds
nor future attempts enter the work counters. In memory only the actual
attempts advance. A new series can use that reservation only after
the previous 64 attempts all missed, with the same job fingerprint and
the expected counters. Checkpoint rewrites invalidate the window,
including on a find, send intent or ACK. The storage format is unchanged.

The original batch scheme eliminates seven out of eight replacements
on a long sequence of misses. [Test.12](compact-checkpoint.md) can
renew on the last running group of the compact window. Each such
renewal covers up to seven further series. Batch mode increases the
maximum number of skipped attempts after abrupt exit from 64 to 512,
about a quarter second at 66 TH/s for
1536×5120. Clean shutdown records exact progress. Each reserved attempt
is still consumed before computation and an interrupted send stays
uncertain. CPU, inference mode and ordinary single scans retain their
existing behavior. The ledger suite reopens real checkpoint snapshots
during rollover, mid-window, after opt-out, across late ACKs and after
a job change. It also compares checkpoint bytes and the sequence of
IDs and seeds with the single-series path.
