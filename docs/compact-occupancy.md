# Compact panel occupancy on SM120

Windows x64, single RTX 5080 Laptop GPU. Only the packed 1536 × 5120
worker changes. In each double-buffered K64 panel it stages one K32
group in registers at a time, keeping both matrix tiles in shared
memory. The packed launch bound requests compiler resources for at
least three blocks of 128 threads per SM. The resulting candidate used
166 registers per thread, zero local memory and zero stack in the
executable inspected with `cuobjdump --dump-resource-usage`.

The grid, number of attempts, rank, tile mapping, milestones, jackpot
comparison and proof format remain the same. No extra allocation or
power policy change. The dense paths, including ordinary shared
inference mode, keep their original group and launch bound.

## Device-only screening

Use the [screening procedure](compact-screening.md) and its signed
input with the 128 × 128 packed kernel in test.13. For every variant
compare all 1,966,080 transcript words to the dense kernel before
timing. Every comparison passed. CUDA events include the matrix and
transcript only. Each MAC counts once. Sample NVML every 125 ms after
warmup. The figures under blocks use the CUDA occupancy API with
128 threads per block and zero dynamic shared bytes. They report the
maximum concurrent blocks on one SM for this build.

| K32 groups staged | Minimum blocks | Registers | Blocks | Forward TeraMAC/s | Reverse TeraMAC/s | SM MHz | W |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 1 | 178 | 2 | 78.362 | 85.341 | 1461.0 | 84.59 |
| 2 | 1 | 178 | 2 | 86.600 | 88.402 | 1578.4 | 90.03 |
| 1 | 3 | 166 | 3 | 87.774 | 88.086 | 1518.7 | 86.27 |
| 2 | 3 | 167 | 3 | 87.849 | 85.806 | 1539.0 | 87.55 |

The last row spilled registers to local memory. The third row gained
only 0.5% over the second by time but averaged about 965 versus 924 MACs
per SM cycle when normalized by sampled clock. Samples are asynchronous.

Two independent screens kept the original register settings. Varying
the number S of adjacent blocks sharing Bt in a grid of (40 S, 12/S)
gave 82.612, 85.624, 83.738 and 85.593 TeraMAC/s for S = 4, 2, 6, 12
in forward and reverse order averaged together. Keep S = 2.
Changing the inner traversal to row-first gave 84.827 versus 84.179
for the original column-first order. Reversing the eight columns on odd
rows gave 86.919. Traversing four rows per column pair and reversing
the pair on odd rows gave 86.899. The two fastest variants also saw
higher SM clocks.

## Interleaved confirmation

Interleave 192-launch groups on the same buffers using the four orders
0132, 1203, 2310, 3021 in rotation. Discard the first 16 orders. For
each interval take the next 32 orders, or 6,144 launches per variant.
Divide the work by each variant's total CUDA event time, excluding
time spent on other variants. Use the same signed input and dense
comparison as above. The variants are numbered as follows.

0. Two groups, original launch bound, row-first with odd rows reversed.
1. Test.13 control.
2. One group, minimum three blocks, original column-first order.
3. One group, minimum three blocks, row-first with odd rows reversed.

| Interval | 0 | 1 | 2 | 3 |
|---|---:|---:|---:|---:|
| First | 83.842 | 83.794 | 86.666 | 85.957 |
| Second | 85.331 | 85.152 | 88.089 | 87.754 |
| Third | 85.789 | 85.419 | 88.349 | 88.125 |
| Fourth | 87.272 | 86.994 | 89.989 | 89.515 |
| Aggregate TeraMAC/s | 85.541 | 85.325 | 88.257 | 87.819 |

Variant 2 led all four intervals (+3.44% aggregate versus the control).
Only that combination advanced to testing in the worker.

## Complete worker

Use the same dedicated GPU, owner lease, bounded supervisor, loopback
v3 job at target one and fresh journal per invocation. Close each
process completely before the next. Keep clocks and power unchanged.
Pass the paths of the two executables below as OLD and NEW, respectively.

* Test.13 `fecaab6f513a7df0381112971fb95a6fb8bbd3239cd0c94bf2707c5e1eaaf7b7`
* Candidate `d0f61034f4a48d7cb19aa80cc103fe17d743514b3c36bb33b64a25ebc73c1e29`

```sh
for path in "$OLD" "$NEW" "$NEW" "$OLD"
do
  python -IB tools/bench_panel_rate.py --miner "$path" --device 0 --seconds 26 --compact --batch
done
for path in "$NEW" "$OLD" "$OLD" "$NEW"
do
  python -IB tools/bench_panel_rate.py --miner "$path" --device 0 --seconds 27 --compact --batch
done
```

Each attempt accounts for 32,212,254,720 MACs. The timer column divides
by the configured seconds. The wall column includes startup and shutdown.
Neither rate is a count of verified shares.

| Order | Build | Timer s | Attempts | Elapsed s | Wall TH/s | Timer TH/s |
|---:|---|---:|---:|---:|---:|---:|
| 1 | 13 | 26 | 60832 | 28.683 | 68.317 | 75.367 |
| 2 | 14 | 26 | 62272 | 26.293 | 76.292 | 77.151 |
| 3 | 14 | 26 | 62080 | 26.287 | 76.072 | 76.913 |
| 4 | 13 | 26 | 61216 | 26.268 | 75.067 | 75.843 |
| 5 | 14 | 27 | 62880 | 29.683 | 68.239 | 75.019 |
| 6 | 13 | 27 | 63616 | 27.312 | 75.029 | 75.897 |
| 7 | 13 | 27 | 64544 | 27.226 | 76.364 | 77.004 |
| 8 | 14 | 27 | 66080 | 27.297 | 77.978 | 78.837 |

The two 26 s samples per build gave 122,048 attempts on test.13 and
124,352 on the candidate. At 27 s each, the counts were 128,160 and
128,960. Over 106 configured seconds per build the aggregate rates
were 76.036 versus 76.979 TH/s (+1.24%). Including start and exit they
were 73.612 versus 74.477 TH/s (+1.18%). The first run of each series
took about 2.68 s longer than its timer. The candidate lost pair 5–6
and won the other three adjacent pairs on both metrics. Thermal and
clock variability remain material at this scale.

A separate follow-up repeated the 26 s order with 35 s timers after
one excluded 12 s run of test.13. Everything else was unchanged.

| Order | Build | Timer s | Attempts | Elapsed s | Wall TH/s | Timer TH/s |
|---:|---|---:|---:|---:|---:|---:|
| 1 | 13 | 35 | 81632 | 35.348 | 74.390 | 75.130 |
| 2 | 14 | 35 | 83616 | 35.284 | 76.336 | 76.956 |
| 3 | 14 | 35 | 82966 | 36.294 | 73.635 | 76.358 |
| 4 | 13 | 35 | 82432 | 36.282 | 73.186 | 75.866 |

The warmed run gained 1.53% on the timer and 1.61% on the wall clock.
Across all three series test.14 won five of six adjacent pairs. Over
176 configured seconds per build the aggregate rates were 75.822 to
76.851 TH/s (+1.36%). The entire worker process lifetimes gave 73.678
to 74.671 TH/s (+1.35%). Use the test.14 Windows `start-compact.bat`
for this mode on a dedicated GPU. To revert, exit the worker cleanly
and use the previous launcher's existing profile and journal.

## Regression checks

The [device checks](bulk-panels.md) on the same laptop passed with
the 1536 × 5120 CPU oracle, with and without storing the final C.
Ten compact reload cases passed (19,660,800 transcript words) including
two context resets. The build passed 25 Linux CPU and 13 Windows CTest
cases and 107 Python tests. All 93 checked native source, build and
test files matched between the development and Windows trees.

Follow the [compact proof procedure](compact-panel.md) and its wide
counterpart on separate loopback jobs. All 66 proofs in each of the
compact and wide rollover captures passed the pinned official checker.
In nonbatch mode use `test_miner_loopback.py --reclaim` on separate
1024² and 1024 × 8192 jobs, adding `--wide` to the latter. Both proofs
in each run passed. These checks cover verification and recovery.
The last [comparison with SRBMiner](compact-checkpoint.md) used test.12.
This screening cannot establish parity or predict performance with vLLM.

## Packaged binary

The Windows package `v0.4.0-test.14-c0b8ba2` contained the tested executable.
All 27 listed assets matched SHA-256 after installation. The personal pool
profile stayed outside the package.

A separate [offline capture](verified-receipts.md) used the same v3 job
and target 2^210, `--seconds 110 --engine neuro --compact --batch`. Run the
checker with `--compact`. All 114 solutions had distinct A roots and passed
the pinned verifier. The first arrived at 0.4320 s and the last at 108.9593 s.
There were 95 in the final 90 s. This check had no paired SRBMiner run.

The following dedicated GPU checks used `start-compact.bat` with the
private Kryptex EU profile, a separate lease for each invocation and
`NEURO_MAX_SECONDS=118`. All trials are included in order. Each worker
exited cleanly and the previous stopped state of SRBMiner was preserved.

| Trial | Jobs | Attempts | Tiles | Found | Sent | Accepted | Rejected | Stale | Lost | Timer TH/s |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 6 | 277760 | 17065574400 | 0 | 0 | 0 | 0 | 0 | 0 | 75.824 |
| 2 | 6 | 280768 | 17250385920 | 0 | 0 | 0 | 0 | 0 | 0 | 76.646 |
| 3 | 6 | 285184 | 17521704960 | 0 | 0 | 0 | 0 | 0 | 0 | 77.851 |
| 4 | 3 | 282624 | 17364418560 | 0 | 0 | 0 | 0 | 0 | 0 | 77.152 |
| 5 | 2 | 284418 | 17474641920 | 1 | 1 | 1 | 0 | 0 | 0 | 77.642 |

Over 590 configured seconds, the 1,410,754 completed attempts averaged
77.023 TH/s. Over the combined 598.788 s launcher lifetime they averaged
75.893 TH/s. The pool acknowledged 1 of 1 submissions. These trials
measure arithmetic throughput and do not estimate long-term earnings.
