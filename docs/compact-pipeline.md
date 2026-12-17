# Compact CUDA timing after test.21

The [released worker](compact-rollover.md) still uses one upload per
attempt. These experiments at commit 926ee9f ran outside the worker on
the RTX 5080 Laptop GPU (60 SMs), using one exclusive GPU lease per
process, the existing power policy and nvcc -O3 -std=c++17 -arch=sm_120.
No experiment below includes the journal, host proof assembly or a pool.
For a worker comparison use [verified deliveries](compact-comparison.md).

## Analysis checkpoint

The [seven standalone sources](experiments/compact-pipeline/) preserve
the exact bytes compiled on Windows. The [run records](experiments/compact-pipeline/runs.json)
include SHA-256 for each source and executable, the test.21 worker digest,
exit status, launch duration and output lines. None of these probes is
linked into the miner. The suffix 22 identifies experiments after
test.21. There is no test.22 package at this checkpoint.

| Source | Scope |
|---|---|
| [time22](experiments/compact-pipeline/time22.cu) | Stream breakdown |
| [prime22](experiments/compact-pipeline/prime22.cu) | Failed validation, exit 9. Retained for analysis only |
| [fence22](experiments/compact-pipeline/fence22.cu) | Early refill with additional synchronization |
| [block22](experiments/compact-pipeline/block22.cu) and [grid22](experiments/compact-pipeline/grid22.cu) | Block mapping |
| [fetch22](experiments/compact-pipeline/fetch22.cu) and [cycle22](experiments/compact-pipeline/cycle22.cu) | Mapped row with fixed and changing slots |

Each source includes the CUDA implementation files directly. Compile
one translation unit at a time with the recorded arguments, then the
source path and `-o` with a separate output path. Use the same native
inputs as 926ee9f. The original probes ran on device zero in separate
bounded processes. The previous GPU state was restored in every case.
For the next implementation review start with
[enqueue_panel](../native/cuda/mining_cuda.cu) and
[scan_and_uniform_kernel](../native/cuda/noise_fuse.cu).

## What the receipt counts support

The 15% deficit in test.20 corresponds to 233 / 198 − 1 = **17.7%**
more solutions needed for parity in those two steady windows. The
previous pair had almost the same NEURO count. The smaller deficit
does not establish a speedup.

| Capture | NEURO | SRBMiner first | SRBMiner last |
|---|---:|---:|---:|
| [12](compact-checkpoint-receipts.json) | 195 | 147 | 147 |
| [15](verified-share-cost-receipts.json) | 183 | 122 | 128 |
| [18](queue-comparison.json) | 199 | 131 | 142 |
| [20](compact-comparison.json) | 198 | 118 | 115 |

For each file check version 3, nbits 0x1b040000, 110 s samples and a
20 s warmup. Count timestamps in [20,110) in each sample and compare
with `after20`. The eight SRBMiner 3.9.2 windows gave 1,050 independent
verifier passes in 720 s. Multiplying by the expected 2^46 MACs per
solution gives an estimate of 102.62 TMAC/s from receipts. This is a
reference across runs with varying clocks and random solution arrivals.
Test.21's 80.363 TMAC/s on Kryptex measures counted arithmetic. Those
two figures cannot establish a paired test.21 performance gap.

## Where the stream time goes

Use the [signed inputs](compact-screening.md#larger-blocks) and
[compact setup](compact-indices.md#reducing-index-traffic). Pack Bt once.
For each visit run six groups of 32 with low seed byte 0…191. Upload
4 KiB from the first input row to device slot zero before each attempt.
Use the combined scan and preparation except for the first preparation
and last scan of each group. Check the last 1,966,080 words and all
192 minimum tile selections against the serialized path with bound
byte 1 set to 2, all other bytes zero. Check the last selection on
CPU. All matched, including 35 misses. Time with bound zero.

Alternate 32 pairs of visits per interval, reversing the order every
pair. Discard one warmup interval. In one visit of each pair insert
five CUDA events around four consecutive stages at index
`1 + (7 * pair + interval + 1) % 15` within each group of 16 attempts.
Both visits use an outer event pair. Each row has 384 internal samples.

| Interval | Plain µs/attempt | Sampled µs/attempt | Upload µs | Previous scan and next noise µs | Apply µs | Multiply and transcript µs |
|---:|---:|---:|---:|---:|---:|---:|
| 0 | 400.326 | 400.929 | 9.043 | 19.364 | 16.628 | 367.930 |
| 1 | 404.108 | 404.508 | 9.213 | 19.932 | 16.461 | 370.720 |
| 2 | 409.113 | 409.822 | 9.153 | 20.463 | 17.071 | 375.495 |
| 3 | 396.992 | 397.878 | 8.638 | 19.653 | 16.450 | 364.902 |

The multiply accounts for 89.0% of the sum of instrumented means.
The internal samples exclude group boundaries and include timestamp
overhead. Their 415.28 µs sum exceeds the 402.63 µs plain mean.
The 9.01 µs mean upload interval is not a prediction of time saved.

## Scheduling alternatives

Use the [four-variant order](compact-geometry.md) with 192 launches
per visit. Check each variant against all 1,966,080 words of the
dense GPU control before timing the packed multiply and transcript.
Each alternative kept three resident blocks per SM. Divide total MACs
by total CUDA event time for each cell. Compare within each row only.

| Block mapping | Two-row stripe | Twelve-row stripe | 6×10, A first | 6×10, Bt first |
|---|---:|---:|---:|---:|
| Linear index, TMAC/s | 88.159 | 86.819 | 87.391 | 87.524 |
| Grid axes, TMAC/s | 88.019 | 88.135 | 88.040 | 88.042 |

Flatten the 80×6 grid in x-major order. For the twelve-row stripe
advance A modulo 12 before advancing Bt. For 6×10 groups alternate
the low and high six A blocks before moving to the next ten Bt blocks.
Vary which operand advances first inside each group. For the second
row use 12×40, 6×10×8 and 10×6×8 grids to avoid integer division.
The control used 166 registers and zero local bytes per thread.
The alternatives used 167–168 registers and 8 local bytes with linear
indexing or 168 registers and zero local bytes with grid axes. The
best grid change was +0.13% with mixed interval results.

A separate experiment primed both K64 slots. All lanes waited for
each slot by phase as usual. After loading the second K32 into
registers, synchronize the block, then issue the next K64 into the
consumed slot from thread zero, skipping the final milestone. Test
this after 0, 16 or 28 of that K32's 32 MMA instructions. Use a
memory clobber on the matrix loads. The initial early refill failed
the word check despite the observed LDSM, barrier and bulk-copy
instruction order. Discard that build without timing it.

With an async proxy fence on all readers before the block barrier
and on the issuing thread afterwards, all 16 checks per variant
passed. This does not isolate the cause of the earlier mismatch.
The control gave 87.628 TMAC/s. The three alternatives gave 56.806,
84.180 and 84.068 with 112, 24 and 8 local bytes per thread. Keep
the original schedule.

## Reading the next row during the previous scan

Keep the first 4 KiB upload of each group of 32. In the control, use
ordinary asynchronous uploads on the same stream for the rest. In
each alternative, replace the remaining 31 copy commands by adding
blocks at the start of the combined scan and preparation grid. Give
the kernel a mapped pointer to a pinned, immutable host row and a
pointer to its destination in the resident signal. Copy one vector
per thread with 128 threads per block. Subtract the number of copy
threads from the linear index of each remaining thread. With 16, 8
or 4 bytes per thread, launch 530, 532 or 536 blocks respectively
instead of 528. The apply kernel follows on the same stream.

Time the complete GPU sequence used in the stream experiment, with
no internal event markers. Use the same four-variant visit order
as the scheduling experiments, 16 warmup orders, then four intervals
of 32 orders with 192 attempts per visit. Use the same seed, bounds
and serialized reference procedure. Source row numbers below are
zero-based indices in the signed input.

* Fixed map uses rows 64…95 as immutable host staging. At attempt
  j, upload row 64 + (j mod 32) to slot j mod 32. Retain the fixed
  map with one-based slot i at logical row 41i for i in 1…32.
* Changing map starts the four-order cycle two orders later. Upload
  row 64 + j to slot s = j mod 64. Clear the logical map at s = 0
  and assign one-based slot s + 1 to logical row 41 × (s mod 37).
  This overwrites 27 previous mappings per series. All 192 source
  rows stay pinned throughout the visit.

Clear device slots before each correctness run. All configurations
matched 192 winner selections (36 and 37 misses respectively), the
last 1,966,080 words and the final 32 or 64 signal rows byte for byte.
The CPU selector agreed on the last transcript in both runs.

| TMAC/s | Upload | 16 bytes | 8 bytes | 4 bytes |
|---|---:|---:|---:|---:|
| Fixed 1 | 80.233 | 81.469 | 81.078 | 81.051 |
| Fixed 2 | 81.855 | 82.545 | 82.724 | 82.900 |
| Fixed 3 | 82.221 | 83.481 | 83.356 | 83.339 |
| Fixed 4 | 82.774 | 83.645 | 83.601 | 83.867 |
| Fixed pooled | 81.760 | 82.776 | 82.678 | 82.776 |
| Changing 1 | 80.682 | 81.446 | 81.231 | 81.691 |
| Changing 2 | 81.034 | 82.037 | 81.734 | 81.840 |
| Changing 3 | 81.207 | 82.266 | 82.235 | 82.193 |
| Changing 4 | 83.280 | 84.524 | 84.322 | 84.373 |
| Changing pooled | 81.538 | 82.552 | 82.364 | 82.510 |

The 16-byte variant gained 1.24% on each pooled run and beat the
control in all eight intervals. These two runs did not time host
staging or reuse a host buffer before the visit completed. The
worker needs its own comparison with fresh rows, bounded slot
lifetimes, an ordinary upload fallback for unmapped memory and
checks for short batches, rewinds, proof verification and recovery
before a release decision. No production path changed.
