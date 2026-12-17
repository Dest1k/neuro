# Compact arithmetic screening after test.11

Use an exclusive lease on the RTX 5080 Laptop GPU. These standalone
SM120 probes used the e1ab394 matrix code with synthetic signed operands.
No live endpoint, solver credit, clock overrides or other GPU workers.
Compile for sm_120 with nvcc -O3 and C++17. Report 1536 × 5120 × 4096
MACs per full panel, each MAC counted once. All timings below exclude
proof delivery. Keep the 128×128 packed launch for the release.

## Larger blocks

Use the dense kernel as the reference for a 1536×5120 input. Start a
32-bit LCG at 131. For each element take the difference of the high
six bits of two successive outputs (multiplier 1664525 and increment
1013904223). Fill A followed by Bt. Pack both with the test.11 swizzle.
One warp computes 64×64, each lane an 8×16 output. Schedule the packed
blocks with a two-block row stripe. A 128×256 or 256×128 block uses
eight warps and moves three 8 KiB slabs per K64 instead of two. Use
dynamic shared storage and opt into the requested amount on the probe
kernel. Check all 1,966,080 transcript words against the dense reference
before timing. Each layout passed the check.

Each series visits rows 0, 1, 2, 3, 3, 2, 1, 0. Enqueue groups of 192
launches between CUDA events, wait for each group, and end a sample
after 5.5 seconds of host time. Exclude groups starting within 1.5 s
of the start. Figures are mean TH/s from the two visits.

| Series | 0 | 1, release control | 2 | 3 |
|---|---:|---:|---:|---:|
| Larger blocks | 78.316 | 84.578 | 86.852 | 84.876 |
| Prefetch depth | 81.340 | 87.151 | 85.202 | 85.326 |
| K128 slabs | 77.011 | 85.045 | 85.222 | 86.413 |

* Larger blocks uses dense row-major inputs as variant 0. Variants 2
  and 3 use 128×256 and 256×128 respectively with two K64 buffers.
  This first probe also checks a device-clock timeout in the new
  barrier wait. The subsequent probes use the release wait function.
* Prefetch depth uses 128×256 with three, two and four K64 buffers
  for variants 0, 2 and 3. Prime all but the last buffer. After waiting
  for a slab, synchronize readers before reusing the previous slot.
* K128 slabs uses 128×128, 128×256 and 256×128 in slots 0, 2 and 3.
  Each copy transfers 16 KiB, covering both K64 halves in one transaction
  per 128 input rows. Synchronize the block once per milestone.

The 128×256 two-buffer candidate gained 2.7% in one screen and lost
2.2% in the next. The best K128 result averaged 1.6% above control
with about 4.3% higher SM clock. No candidate showed a repeatable
advantage large enough to justify a new launch constraint.

## Component screen

A second synthetic probe keeps Bt fixed. Use 32 active slots in the
compact row map at multiples of 41 starting with row 41. Initialize
the first 64 signal rows with the same LCG, label bytes 12 and 7,
and seed bytes j, 2, 1, all other label and seed bytes zero. Change j
from 0 to 191 per group. Variant 0 keeps A fixed. Use j=62 to compare
all 1,966,080 words across the four variants before timing. Use the
same group and time limits as the larger-block screen.

| Component | Forward TH/s | Reverse TH/s | Mean SM MHz | Mean W |
|---|---:|---:|---:|---:|
| Packed multiply only | 79.530 | 83.952 | 1463 | 82.70 |
| Add fresh A preparation | 81.646 | 83.774 | 1584 | 87.37 |
| Add scan with bound zero | 78.025 | 75.769 | 1547 | 84.97 |
| Add pinned 4 KiB signal copy | 76.718 | 77.179 | 1554 | 85.38 |

Different clocks and input reuse prevent subtraction of adjacent rows
to measure stage latencies. The two complete scans are close enough
to deprioritize optimizing the host copy in isolation. These rates
exclude journaling, the real job stream, proof building and network I/O.

## Concurrent scan

Repeat the complete component screen with a 192-element winner array.
On a nonblocking main stream, prepare A, wait for the corresponding
previous scan to release the output slot, then multiply. Record a
ready event for the side stream. That stream waits, scans, and records
a completion event before the slot can be reused. Drain both streams
before stopping the timer. Variant 0 runs serially on the main stream
without those events. Variant 2 alternates two output slots. Variants
1 and 3 allow only preparation and the 4 KiB copy to overlap scanning.

Validate all 192 indices per mode and the last 1,966,080 transcript words
against variant 0. The first fixture used byte 30 of a big-endian bound
and correctly stopped before timing because there were no hits. With
byte 1 set to 1 and all other bytes zero, 109 hits and 83 misses matched
in every mode. Return to bound zero before timing.

| Mode | Scan threads | Forward TH/s | Reverse TH/s | Mean TH/s |
|---|---:|---:|---:|---:|
| Serial | 256 | 70.776 | 77.216 | 73.996 |
| One output slot | 256 | 72.740 | 73.442 | 73.091 |
| Two output slots | 256 | 69.000 | 73.447 | 71.224 |
| One output slot | 128 | 74.365 | 73.378 | 73.871 |

The serial control saw the lowest initial clock and still led on
average. Keep one stream and one transcript allocation. The extra 7.5
MiB for another slot and cross-stream event management did not pay off
in these runs.

## Sensitivity to start time

Using the [test.11 matched receipts](early-submit-receipts.json), sum
the count of `time_s` entries at or above the given cutoff for each
engine. All four samples ended 62 seconds after notification.

| Seconds excluded per trial | NEURO | SRBMiner | Deficit |
|---:|---:|---:|---:|
| 0 | 110 | 138 | 20.3% |
| 12 | 85 | 138 | 38.4% |
| 16 | 78 | 127 | 38.6% |
| 20 | 73 | 117 | 37.6% |
| 25 | 64 | 101 | 36.6% |
| 30 | 57 | 82 | 30.5% |

These are nested windows from the same runs, with the extra cutoffs
chosen after capture. They provide no additional independent samples.
The direction of the gap holds throughout. For the next sustained
comparison, preselect 110 seconds per trial with 20 seconds of warmup
and keep the full interval as a separate user-visible startup metric.

## Compact depth on the test.15 kernel

On the same RTX 5080 Laptop GPU, increasing K alone reduced arithmetic
throughput in both directions. Keep K = 4096. The SRBMiner receipts
use K = 65536 with a different field and tile mapping. This screen
keeps NEURO's 1536 × 5120 field, contiguous 8 × 16 tiles and rank 128.
It does not establish how SRBMiner schedules work. No proof, share,
noise generation, jackpot scan or pool traffic enters this comparison.

| K | Packed inputs + transcript MiB | Forward TMAC/s | Reverse TMAC/s | Mean TMAC/s | SM MHz | W | Memory activity % |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 4096 | 33.5 | 83.477 | 85.471 | 84.474 | 1463 | 84.1 | 0.0 |
| 8192 | 67 | 77.587 | 83.161 | 80.374 | 1404 | 87.2 | 12.7 |
| 16384 | 134 | 59.346 | 64.501 | 61.924 | 1062 | 86.2 | 45.7 |
| 65536 | 536 | 61.479 | 63.562 | 62.521 | 1068 | 87.6 | 48.9 |

The table gives the active input and output buffers for one shape.
The probe stages several shapes for comparison. Memory activity is
the NVML utilization sample for reads or writes. A zero reading does
not imply zero bytes moved. Sample NVML at 125 ms intervals after
1.5 seconds per visit, averaging the two visit means. The high-K
shapes saw lower clocks and higher memory activity at similar board
power. Those measurements alone cannot isolate a hardware cause.

### Reproduce the depth screen

Use the repository revision that introduced `tools/generate_compact_depth.py`
and its test.15 kernel. Generate in the repository root with a fresh
output path and compile in a CUDA-enabled developer shell.

```sh
python -IB tools/generate_compact_depth.py depth16.cu
nvcc -arch=sm_120 -O3 -std=c++17 -Xptxas=-v -I native/include -I native/cuda depth16.cu -o depth16.exe
```

The generated source must match SHA-256
`64382dad382d906c8b9fb0327406bb28b88dfa9b46f0e435de09c5d5f008b828`.
The tested Windows executable had SHA-256
`41fa440eec418c32ae59dee8d2977dce5918c4eb72c98e4de4771d976963db50`.
Use the exclusive lease and a 70-second process-tree watchdog on a
dedicated single-GPU host. Run the probe without arguments on device 0.

The control runs the release specialization. The other depths change
the stride and number of milestones in a private copy. Generate one
signed input at K = 65536 with the LCG above and use row prefixes for
shorter depths. The dense calculation is checked on the CPU for tiles
0, 31357 and 61439 at all 512 milestones. All 45,219,840 packed words
across the four shapes matched the corresponding dense prefixes.

Each CUDA event pair covers 192 × 4096 / K launches. The result fields
are variant index, equivalent 4096-depth launches, seconds, and TMAC/s.
Multiply the equivalent launches by 32,212,254,720 and divide by seconds
and 10^12. The two visits each last 5.5 seconds. Exclude event groups
starting before 1.5 seconds and take the mean of the two rates.

| K | Forward launches | Seconds | Reverse launches | Seconds |
|---:|---:|---:|---:|---:|
| 4096 | 10368 | 4.0008464 | 10560 | 3.9798408 |
| 8192 | 4800 | 3.9857077 | 5184 | 4.0160094 |
| 16384 | 1872 | 4.0643692 | 2016 | 4.0271954 |
| 65536 | 480 | 4.0239522 | 492 | 3.9893801 |

The last table counts actual launches. Multiply by K / 4096 before
using the equivalent-launch formula.
