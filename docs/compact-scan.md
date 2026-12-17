# Compact batch scan and job turnover on SM120

Windows package `v0.4.0-test.17-8ee9309` uses commit
`8ee930903fdedba165427641bdbd4db4c8959062` and executable SHA-256
`ed9ed1e4b5825a5f67d206a150782b19742f952a994f232f1394d9e2f05c83df`.
The reference worker was [test.16](compact-indices.md). Both ran on
the same RTX 5080 Laptop GPU, one at a time under an exclusive lease
and a process-tree timeout with the normal power and display policy.

## Production CUDA change

Each sparse 1536 × 5120 batch starts with the usual uniform noise and
index preparation. Each later attempt combines that preparation with
scanning the previous transcript. The first 61,440 threads scan. The
next 6,144 produce noise, including 512 that also generate pairs.
Blocks have 128 threads. The seed and bound are copied by value and
the result slot retained before the producer can reuse the panel.
The next multiply reuses the transcript on the same stream after both
ranges finish. An ordinary final scan covers the last supplied panel,
including short groups. No new resident allocations.

A full group costs 97 compute kernel launches, down from 128. Count
one initial preparation, 32 applications, 32 multiplies, 31 combined
launches and the final scan. Copies and clears are outside that count.
The dense path, wide worker, controller and journal format are unchanged.
Use [the controlled launcher](compact-panel.md) for shared GPUs.

## Validation

The fresh build used 93 matching native source and build inputs.
Source checks, arithmetic fixture checks, 25 Linux and 15 Windows
CTest cases and 118 selected Python tests passed.

```sh
neuro_attempt_cuda_bench --compact-batch-check
neuro_noise_probe --device 0 --compact --tall
neuro_attempt_cuda_bench --compact-reload
```

The batch probe ran 64 separate GPU transcripts through the CPU
`first_tile_at_most` selector. The reference had eight misses, eight
tile-zero hits and 48 other winners. All 76 selections matched across
groups of 1 and 3, early stops at 3 of 7 and 1 of 6, a group of 4 after
a producer exception at 3 of 6 and two full groups of 32. The producer
overwrote the same object on each call. The noise probe matched
93,327,360 bytes. The reload probe matched ten nonzero winning offsets
and 19,660,800 transcript words. The [pinned verifier](verified-receipts.md)
accepted 66 proofs for each of compact and wide across seed rollover,
and two proofs each for ordinary 1024² and wide after forced reclaim.
See [rollover and recovery](compact-occupancy.md) for the procedure.

## Four pairs of worker runs

Use a fresh temporary profile per run with the two versions in the
order shown. Target one yielded no hits. Each counted attempt represents
32,212,254,720 MACs. The timer rate uses the configured 20 s interval.
The wall rate includes process startup and shutdown.

```sh
python -IB tools/bench_panel_rate.py --miner "$EXE" --device 0 --seconds 20 --compact --batch
```

| Order | Test | Attempts | Elapsed s | Wall TMAC/s | Timer TMAC/s |
|---:|---:|---:|---:|---:|---:|
| 1 | 16 | 46688 | 22.6982 | 66.257 | 75.196 |
| 2 | 17 | 47872 | 20.2921 | 75.993 | 77.103 |
| 3 | 17 | 47360 | 20.3072 | 75.125 | 76.279 |
| 4 | 16 | 47862 | 20.3163 | 75.887 | 77.087 |
| 5 | 17 | 47264 | 20.3146 | 74.945 | 76.124 |
| 6 | 16 | 47680 | 21.0601 | 72.929 | 76.794 |
| 7 | 16 | 47392 | 20.2793 | 75.279 | 76.330 |
| 8 | 17 | 48480 | 20.3711 | 76.660 | 78.083 |

Across 80 timer seconds per program, test.16 completed 189,622 attempts
at 76.352 TMAC/s and test.17 completed 190,976 at 76.897 TMAC/s.
The observed difference was +0.714%. Test.17 won two of four adjacent
pairs. Total process time was 84.354 and 81.285 seconds respectively
(72.411 and 75.681 TMAC/s). Startup variability and the split pair
result leave the sustained gain uncertain.

The [latest paired comparison to SRBMiner](verified-share-cost.md)
used test.15. In the equal steady intervals that worker delivered
183 independently verified solutions against 250 for SRBMiner,
a 26.8% deficit. The no-hit rates here cannot update that comparison.

## Changing a job with submissions outstanding

Run the capture on Windows with a fresh folder and the executable
digest above. Copy only the capture to the offline verification host.
The checker is pinned by SHA-256 and checks each proof against the
header assigned to that job, using the official verifier at
`0dbdb2ffd8b81193a5079bb67a59aecc10ad501c`.

```sh
python -IB tools/bench_compact_turnover.py --miner "$EXE" --sha256 "$SHA" --folder "$FRESH"
python3 -IB tools/bench_compact_turnover.py --reference "$CHECKER" --folder "$COPY"
```

The local TCP peer issues five distinct v3 headers. The first four
use target 2^235. On the third submission for each job the peer
replaces the job before sending the acknowledgment. The last target
is one. Each run has a ten-second worker limit.

| Worker | Jobs | Attempts | Tiles | Found | Sent | Local ACK | Rejected | Local discard | Unknown | Verified |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Build | 5 | 21145 | 1299148800 | 25 | 16 | 16 | 0 | 9 | 0 | 16 |
| Package | 5 | 21015 | 1291161600 | 23 | 16 | 16 | 0 | 7 | 0 | 16 |

Both traces had four submissions per productive job. In each trace,
four old-job packets arrived after the peer sent a replacement,
one per change. Those packets may already have been in flight.
No old-job packet followed the first submission for a newer job.
The checker rejected a copy with the fourth proof reassigned from
job 0 to job 1 while retaining a valid order and sufficient counts.
These are local receipts only. Public pool credit is separate.

## Two isolated CUDA screens

These development experiments are outside the package. Use the
[LCG inputs](compact-screening.md) and 128 × 128 packed two-stripe
multiply with K = 4096. Cycle through orders 0132, 1203, 2310, 3021
and divide total MACs by total CUDA event time for each variant.

### Physical transcript order

Each plane has 61,440 words. Test four placements. Keep the current
logical order for mode 0. For mode 1 put the 32 lanes of each 64 × 64
warp tile together in row-major tile order. For mode 2 use
`(blockIdx.y * gridDim.x + blockIdx.x) * 128 + threadIdx.x` in the
striped grid. For mode 3 put the 128 threads together by row-major
128 × 128 tile. Invert the layout on a hit before taking the minimum
logical index. All 1,966,080 words per variant matched the dense
control after inverse mapping. All modes agreed on the 192 selections
including four misses with target byte 1 set to 4, low seed byte
0…191 and remaining bytes zero.

Time 192 multiplies with scan at target zero per visit. Warm up for
16 orders and measure four intervals of 32 orders each.

| Layout | TMAC/s | Change |
|---|---:|---:|
| Logical | 84.841 | — |
| Warp | 83.563 | −1.51% |
| Grid | 85.331 | +0.58% |
| Row-major blocks | 84.162 | −0.80% |

The grid order needs a compatible resident replay and a worker-level
comparison before adoption.

### Cluster multicast

Test only the multiply and transcript. Share Bt across adjacent blocks
with mask 3 in a two-block cluster. For four blocks arranged 2 × 2,
share A with masks 5 and 10 and Bt with masks 3 and 12. Use alternating
K64 buffers with cluster synchronization at each step and 16,384
expected bytes on each local transaction barrier. Logical global
slab requests across 480 blocks drop from 480 MiB to 360 and 240 MiB.
SM120 is outside the targets recommended for multicast performance in
[NVIDIA's PTX bulk copy instructions](https://docs.nvidia.com/cuda/parallel-thread-execution/index.html#data-movement-and-conversion-instructions-cp-async-bulk).

The long run exceeded the 112 s watchdog. After confirming the GPU
was released, a short run matched all 1,966,080 words per mode against
the dense control. Use one warmup order and four intervals of four
orders with just three launches per visit.

| Variant | Burst TMAC/s |
|---|---:|
| Normal launch | 135.52 |
| Two blocks with local copies | 96.15 |
| Two blocks with multicast | 0.660 |
| Four blocks with multicast | 0.332 |

The radically different visit durations make the short control bursts
unsuitable for estimating sustained throughput. The multicast results
rule out these implementations on this laptop.

## Packaged worker on Kryptex EU

All 28 files matched the SHA-256 manifest before and after the runs.
The launcher reads the existing private local profile. No personal
configuration is packaged. Run `start-compact.bat` with
`NEURO_MAX_SECONDS=118` on a dedicated GPU. To revert, exit cleanly
and run test.16 under the same account.

| Trial | Jobs | Attempts | Tiles | Found | Sent | Accepted | Rejected | Stale | Unknown | Timer TMAC/s |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 2 | 281440 | 17291673600 | 0 | 0 | 0 | 0 | 0 | 0 | 76.829 |
| 2 | 4 | 279680 | 17183539200 | 2 | 2 | 2 | 0 | 0 | 0 | 76.349 |

Each trial exited normally and restored the prior stopped state.
Process lifetimes were 120.637 and 120.745 seconds. Aggregate counted
work was 76.589 TMAC/s by timer and 74.881 TMAC/s by process time.
The two pool acknowledgments confirm compatibility. That sample is
too small to infer an effective share rate or a gain over SRBMiner.
