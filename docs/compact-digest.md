# Compact scans and queued submissions after test.18

## Processing a ready replacement before the next submission

The [test.18 timing runs](queue-delivery.md) used a single job.
The first job-change check sent a notification before acknowledging
the third submission. Reversing those two messages exposed a different
case when several results are already queued.

The regression fixture holds the reader until the producer has three
verified hits ready. The scripted transport replies from the first
send with an acknowledgment and a new job, both readable immediately.
The old engine consumed the acknowledgment and could send a second
old proof before parsing the replacement. The new test failed on
`f0de060` with that order.

The network thread now checks for ready frames before committing a
queued result. Every frame goes through the normal response and job
handling, with deadline checks between frames. If a new job invalidates
the queued ticket, the old result is recorded as a local discard.
Only one proof is sent and acknowledged in the regression. Both other
finds are discarded with zero unknown outcomes. Send intent is still
durable before writing bytes and an uncertain request is never resent.

Limit consecutive nonblocking reads while a proof can be sent to 33
frames. This covers one full outstanding request window of 32 plus
one notification. With a first ACK and 64 ready difficulty frames,
exactly 32 difficulty frames remain queued at the second send. This
bounds delay under continuous input. A notification beyond the bound,
an incomplete frame or a message still in transit can still race a send.

## Fixed word indices in the combined compact scan

The [device screen](queue-delivery.md#compact-cuda-experiments-outside-the-release)
favored fixed indices in the scan. Use the existing keyed BLAKE3
round schedule as a compile-time constant for the previous panel's
scan within the combined CUDA launch. There are exactly 32 milestones.
Word q of the digest input uses the first plane q rotated left by 13,
XORed with plane q+16. The normal host path, final scan, wide and dense
scans and noise generation retain their original selection logic.

The release kernel used 72 registers per thread and a 64-byte stack
according to `cuobjdump --dump-resource-usage`. Its complete worker
measurement is separate from the 64-register development experiment.

## Checks

The host compared both schedule variants with pinned BLAKE3 on 8192
inputs. The GPU check used the first and last transcripts of a 64-attempt
series. For each of the 61,440 tiles in each transcript, the portable
CPU code built the message using the ordinary milestone loop and
computed the digest. Every byte of all 122,880 fixed-schedule GPU
digests matched. The remaining batch tests compared 76 winner indices,
including misses, early termination and restart after producer failure.

```sh
neuro_attempt_cuda_bench --compact-batch-check
neuro_noise_probe --device 0 --compact --tall
neuro_attempt_cuda_bench --compact-reload
```

The noise probe compared 93,327,360 bytes and the reload probe checked
ten nonzero winners and 19,660,800 transcript words. The independent
checker accepted 66 compact and 66 wide rollover proofs and four more
across two forced context reclaims. Follow the [rollover procedure](compact-occupancy.md)
using the SHA-256 below. All 25 Linux and 15 Windows host tests and 123
selected Python tests passed, including both loopback message orders.
The separate CPU replay client passed all 19 protocol and 15 recovery
scenarios with 45 independently checked submissions.

## Reproduction on a dedicated single GPU

Use one worker, an exclusive GPU lease, a bounded process supervisor
and a fresh private working directory per run. These trials used an RTX
5080 Laptop GPU on Windows with the usual clock and power policy.
The compact override is for a dedicated card. The ordinary inference
controller uses a different profile.

```sh
python -IB tools/bench_panel_rate.py --miner "$EXE" --device 0 --seconds 20 --compact --batch
```

Use the [test.18 executable](queue-delivery.md) and the candidate in the
order shown. Each attempt counts 32,212,254,720 MACs. The timer rate uses
20 s per process and the wall rate includes startup and shutdown. Target
one isolates work without proof delivery. Both workers start from a
fresh journal.

| Order | Test | Attempts | Elapsed s | Wall TMAC/s | Timer TMAC/s |
|---:|---:|---:|---:|---:|---:|
| 1 | 18 | 46688 | 22.6394 | 66.429 | 75.196 |
| 2 | 19 | 48128 | 20.2812 | 76.441 | 77.516 |
| 3 | 19 | 47008 | 20.2921 | 74.622 | 75.712 |
| 4 | 18 | 46572 | 20.3620 | 73.676 | 75.009 |
| 5 | 19 | 48608 | 20.2826 | 77.198 | 78.289 |
| 6 | 18 | 47136 | 21.1905 | 71.653 | 75.918 |
| 7 | 18 | 48224 | 20.2059 | 76.879 | 77.670 |
| 8 | 19 | 48640 | 20.3183 | 77.113 | 78.340 |

Across 80 timer seconds per version, test.18 completed 188,620
attempts at 75.948 TMAC/s and test.19 completed 192,384 at
77.464 TMAC/s. The observed change was +2.00% with the new build
ahead in all four adjacent pairs. Elapsed process time totaled
84.398 s and 81.174 s, giving wall rates of 71.991 and 76.343 TMAC/s.
Startup varied considerably. The timer estimate is specific to this
field and job. The [test.18 direct comparison](queue-delivery.md#srbminer-and-test18-on-the-same-laptop)
still records a 27.1% deficit in steady verified solutions against
SRBMiner. This no-hit test cannot update that estimate.

## Windows release

The package `v0.4.0-test.19-5ab2d64` includes the queue fix
`682fe3ddf8505fed82bb01dc58472d9dd0c470b4` and the scan change
`5ab2d64ab5779ddcafdc66ce004da13baf510f44`. The worker SHA-256 is
`5305a2f96528e88828217600a0b16623c97a0463d9ed0ab59074438bf940d7f9`.
The private profile remains outside the release. For rollback, stop
the worker cleanly and launch the previous version's
`start-compact.bat` under the same account.

### Job changes

Use fresh folders for each [turnover capture](compact-scan.md#changing-a-job-with-submissions-outstanding).
Adding `--ack-first` sends the third acknowledgment and the replacement
notification together, in that order. Omit the option for the original
two writes in reverse order. A single write does not guarantee a single
TCP read. Validate both captures offline against each assigned header.

```sh
python -IB tools/bench_compact_turnover.py --miner "$EXE" --sha256 "$SHA" --folder "$FRESH" --ack-first
python3 -IB tools/bench_compact_turnover.py --reference "$CHECKER" --folder "$COPY"
```

| First message | Attempts | Tiles | Found | Sent | Local ACK | Discarded | Verified |
|---|---:|---:|---:|---:|---:|---:|---:|
| ACK | 22156 | 1361264640 | 12 | 12 | 12 | 0 | 12 |
| Notification | 22252 | 1367162880 | 12 | 12 | 12 | 0 | 12 |
| Notification | 22380 | 1375027200 | 12 | 12 | 12 | 0 | 12 |
| ACK | 22380 | 1375027200 | 12 | 12 | 12 | 0 | 12 |

All 16 replacements across the four runs had three submissions per
productive job, with no older job packets observed after replacement.
All 48 local receipts passed the pinned independent checker. The
scripted regression separately covers three verified shares waiting
in the queue at the same time. Neither test establishes a zero stale
rate on the public network.

### Kryptex EU

Run the packaged `start-compact.bat` with `NEURO_MAX_SECONDS=118`
under the same account and a bounded process supervisor.

| Trial | Jobs | Attempts | Tiles | Found | Sent | Accepted | Rejected | Stale | Unknown | Timer TMAC/s |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 4 | 290176 | 17828413440 | 0 | 0 | 0 | 0 | 0 | 0 | 79.214 |
| 2 | 7 | 288288 | 17712414720 | 1 | 1 | 1 | 0 | 0 | 0 | 78.698 |

Both sessions exited cleanly and restored the previous stopped state.
Total process time was 241.505 s. Aggregate counted work was
78.956 TMAC/s by timer and 77.156 TMAC/s including startup and shutdown.
All 28 files matched the SHA-256 manifest before and after the checks.

The pool accepted the only submission, in the second trial. The first
trial found no shares. This confirms live delivery for this package.
One acceptance cannot establish a sustained share rate or a reliable
comparison with SRBMiner.
