# Compact noise and field screening on SM120

These trials used a single RTX 5080 Laptop GPU on an exclusive lease
with the power and display policy unchanged. No inference requests.
The previous Windows executable was [test.15](verified-share-cost.md).
The proposed change affects only packed A preparation for the existing
1536 × 5120 field. No new profile, journal format or proof geometry.

## Reducing index traffic

For rank 128 the first index lies in 0…127 and the XOR mask in 1…127.
Their XOR also fits in seven bits. The packed CUDA path writes the same
8,192 indices in donor order as bytes. One thread reads four pairs as
one aligned uint2 instead of two uint4 vectors. Across 384 groups of
four rows this reduces requested index loads from 12 to 3 MiB per
attempt. These are logical loads. Caching affects actual DRAM traffic.
The scratch allocation stays at 32 KiB so switching to the ordinary
32-bit path does not require reallocation.

For a separate component screen use signed inputs from the
[LCG screen](compact-screening.md). Copy the first 64 rows to the
signal slots. Map slot i to row 41i for i in 1…32. Seed bytes are
j, 2, 1 and label bytes are 12, 7 with all remaining bytes zero.
Repeat the packed A preparation only, with j cycling from 0 to 255
three times per CUDA event group. Visit variants in order 01233210.
Discard groups starting in the first 1.5 s of each 5.5 s visit.
Each alternative matched 31,457,280 control bytes across checks with
0, 1, 7, 32 and 64 active slots at rows 41i modulo 1536.

| Variant | Forward µs | Reverse µs | Mean µs |
|---|---:|---:|---:|
| Original | 20.483 | 19.737 | 20.110 |
| Shortcut for four empty rows | 20.006 | 19.754 | 19.880 |
| Byte indices | 18.104 | 17.288 | 17.696 |
| Both | 18.067 | 17.907 | 17.987 |

Byte indices alone saved 12.0% of preparation time here. This covers
two CUDA kernels. Neither the matrix multiply nor the scan, proof or
network costs are included. Keep the existing empty-row handling.

## Alternatives on the same laptop

The original packed 128 × 128 block averaged 85.770 TMAC/s for the
matrix and transcript alone. A 192 × 128 block packs a 12 KiB A slab
and an 8 KiB Bt slab at each K64 step, using 192 threads with two
blocks per SM as the requested launch bound. Requested slab reads
per field drop from 480 to 400 MiB. All 1,966,080 transcript words
agreed with the dense GPU control. With one, two or four successive
blocks sharing Bt the respective means were 74.042, 75.931 and
75.463 TMAC/s. The lower traffic did not offset the slowdown.

For field screening keep the original 128 × 128 packed block. Include
one pinned 4096-byte row upload, A preparation with original 32-bit
indices, multiply, transcript and jackpot scan at bound zero. Map
32 slots to rows 23i. Use the same seeds as above with j cycling
from 0 through 191 per group. Compare all words against the dense
path at j = 62 before timing. The initial forward and reverse visits
used 1536 × 5120, 1280 × 6144, 1024 × 7680 and 768 × 10240.
Their means were 77.698, 80.046, 77.084 and 73.215 TMAC/s.

Recheck the first two fields with the [interleaved order](compact-occupancy.md)
and two additional fields with 360 and 540 blocks. Discard the first
16 orders. Each subsequent interval contains 32 groups per field.

| Field | Interval 1 | Interval 2 | Interval 3 | Interval 4 |
|---|---:|---:|---:|---:|
| 1536 × 5120 | 76.672 | 78.673 | 78.790 | 79.710 |
| 1280 × 6144 | 77.430 | 79.374 | 79.430 | 80.174 |
| 1024 × 5760 | 74.615 | 76.571 | 76.379 | 77.307 |
| 1536 × 5760 | 76.852 | 79.115 | 79.101 | 80.110 |

The lead of 1280 × 6144 fell to about 0.8% with interleaving. Its
larger Bt and smaller A would add 3 MiB of resident matrix storage.
These tests exclude CPU commitment work and job changes. Keep the
existing supported field list pending stronger evidence.

## Interleaving the scan and the next preparation

Use the same field screen at 1536 × 5120, slots 1…32 at rows 41i,
j = 0…191, and one winner index per launch. Compare the original
two preparation kernels, test.16 and two scratch variants. The scratch
variants process 32 attempts per group. Emit an ordinary initial
uniform step. For each subsequent attempt give the first 61,440 threads
the previous jackpot scan and the remaining 6,144 threads the current
uniform and permutation work. Use the previous seed for the scan and
the current seed for the uniform step. End with a separate final scan.

The fixed correctness target had big-endian byte 1 set to 2 with all
other bytes zero. All four variants agreed on 157 winning indices,
35 misses and the 1,966,080 final transcript words. The last winner
index also matched a CPU scan. Set the target to zero for timing.

| Variant | Interval 1 | Interval 2 | Interval 3 | Interval 4 | Pooled TMAC/s |
|---|---:|---:|---:|---:|---:|
| Original | 76.612 | 79.306 | 79.012 | 79.899 | 78.687 |
| Byte indices | 77.098 | 80.023 | 79.668 | 80.483 | 79.296 |
| Combined, 128 threads | 77.908 | 80.604 | 80.288 | 81.082 | 79.952 |
| Combined, 256 threads | 77.446 | 80.152 | 79.584 | 80.435 | 79.387 |

Divide summed MACs by summed event time. The byte representation
gained 0.77% over the original in this separate device-side check.
Combining the scan and next preparation at 128 threads would have
added 0.83% in this test. Test.16 keeps the original launch order.
A production combination must correctly flush a partial group, handle
producer cancellation and preserve the previous seed, bound and winner
slot when a caller reuses its input object.

## Test.16 paired worker comparison

Use one worker at a time under a lease with a fresh temporary profile
and a bounded process supervisor. Use test.15 and test.16 in the order
below on the same laptop with the default clock and power policy.

```sh
python -IB tools/bench_panel_rate.py --miner "$EXE" --device 0 --seconds 20 --compact --batch
```

The job has target one and measures counted work. Each attempt
represents 1536 × 5120 × 4096 MACs. Timer rates divide by 20 seconds,
wall rates include process startup and exit. Each MAC counts once.

| Order | Test | Attempts | Elapsed s | Wall TMAC/s | Timer TMAC/s |
|---:|---:|---:|---:|---:|---:|
| 1 | 15 | 45728 | 22.6380 | 65.068 | 73.650 |
| 2 | 16 | 46656 | 20.2661 | 74.158 | 75.145 |
| 3 | 16 | 46016 | 20.2866 | 73.067 | 74.114 |
| 4 | 15 | 46208 | 21.1188 | 70.481 | 74.423 |
| 5 | 16 | 47052 | 20.2448 | 74.866 | 75.783 |
| 6 | 15 | 46112 | 20.3128 | 73.125 | 74.269 |
| 7 | 15 | 46656 | 21.2338 | 70.778 | 75.145 |
| 8 | 16 | 47360 | 21.2169 | 71.904 | 76.279 |

Across 80 configured seconds per executable, test.15 completed 184,704
attempts and test.16 completed 187,084. The timer rates were 74.372
and 75.330 TMAC/s (+1.29%). Test.16 led in three of four adjacent
pairs. Total process time was 85.303 and 82.014 seconds respectively.
Startup varied considerably. The small timer difference needs longer
repeats and cannot establish a change in relative speed to SRBMiner.

### Correctness

The Windows CUDA miner SHA-256 is
`840304c26f7c4eeb9fde47618ea7d7f69684b977b9a541510c85ba67cce23168`.
The 25 Linux checks, 15 Windows host checks and 112 selected Python
tests passed. The host test checks the entire byte representation
against the pinned donor with guards on both sides. The compact CUDA
probe poisons all 32 KiB before each launch. It checks every packed
index against the donor and the unused 24 KiB against the poison.

```sh
neuro_noise_probe --device 0 --compact --tall
neuro_attempt_cuda_bench --compact-reload
```

The noise probe compared 93,327,360 bytes. The reload probe checked
ten nonzero winning offsets and 19,660,800 transcript words. The
[pinned verifier](verified-receipts.md) accepted all 66 rollover
proofs for each of compact and wide. The ordinary 1024² and wide
reclaim checks produced two verified proofs each. The loopback
procedures are described in [compact panel](compact-panel.md) and
[occupancy](compact-occupancy.md).

## Windows package and Kryptex EU

The installed package `v0.4.0-test.16-c37faf9` uses commit
`c37faf9601ed037923b1ff2543950f844fdc0590`. All 27 files matched
the SHA-256 manifest both before and after the test. The launcher
uses the existing private local profile. No personal configuration
files are part of the release. For rollback, stop the worker cleanly
and run the previous `start-compact.bat` under the same account.

One supervised run used `start-compact.bat` with
`NEURO_MAX_SECONDS=118` and an exclusive GPU lease.

| Trial | Jobs | Attempts | Tiles | Found | Sent | Accepted | Rejected | Stale | Lost | Timer TMAC/s |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 3 | 279872 | 17195335680 | 1 | 1 | 1 | 0 | 0 | 0 | 76.401 |

Process lifetime was 120.683 seconds (74.702 TMAC/s including startup
and exit). The previous stopped state was restored. This single
acknowledgment confirms pool interoperability only. The last paired
comparison with SRBMiner is still the [test.15 comparison](verified-share-cost.md).
