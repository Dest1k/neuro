# Compact tile and data movement experiments on the RTX 5080 Laptop GPU

These three CUDA experiments retain K = 4096 and rank 128. They are
isolated arithmetic screens using synthetic inputs. None of the alternate
geometries or load paths is in the released worker. The cost of building,
checking and sending proofs is outside the measurement.

Start with the [packed lane kernel](../native/cuda/fullk_lane.cuh) at
5ef8a71. Use the same signed [LCG input](compact-screening.md#larger-blocks),
row-major A then Bt, the two-block row stripe and a single leased GPU.
Keep the ordinary power, fan and clock policy. Compile with nvcc -O3
-arch=sm_120 -std=c++17. Use one process per screen under a 90 s
process-tree timeout. Reject any word mismatch before timing.

Each order visits the four variants in the sequence 0132, 1203, 2310 or
3021, cycling in that order. Each visit uses one pair of CUDA events
and synchronizes on the second. Exclude 16 warmup orders. Each reported
interval contains 32 full orders. Divide counted MACs by total event
time over the four intervals for the pooled throughput. Rates are
trillions of MACs per second. Compare only within the same screen.

| Screen | Variant | 1 | 2 | 3 | 4 | Pooled | Change |
|---:|---|---:|---:|---:|---:|---:|---:|
| 1 | 8×16, 128×128 control | 83.551 | 85.885 | 87.776 | 86.852 | 85.987 | — |
| 1 | 16×12, 128×192 | 87.212 | 87.452 | 88.475 | 87.919 | 87.762 | +2.06% |
| 1 | 16×12, 256×96 | 86.532 | 87.384 | 87.782 | 87.158 | 87.212 | +1.42% |
| 1 | 16×12, 128×96 | 78.023 | 79.424 | 80.416 | 79.596 | 79.355 | -7.71% |
| 2 | 8×16, packed control | 84.704 | 86.290 | 86.124 | 86.137 | 85.809 | — |
| 2 | 16×16, logical | 85.750 | 87.087 | 87.157 | 87.069 | 86.762 | +1.11% |
| 2 | 16×16, grid | 85.471 | 87.192 | 87.161 | 87.258 | 86.764 | +1.11% |
| 2 | 16×16, combine at scan | 84.805 | 86.306 | 86.559 | 86.308 | 85.989 | +0.21% |
| 3 | Bulk copy control | 89.375 | 91.389 | 90.051 | 88.279 | 89.759 | — |
| 3 | Direct 1, three blocks | 81.300 | 82.849 | 81.446 | 79.874 | 81.354 | -9.36% |
| 3 | Direct 2, two blocks, LDG | 73.892 | 75.177 | 74.014 | 72.763 | 73.952 | -17.61% |
| 3 | Direct 1, two blocks, LDG | 72.711 | 74.386 | 73.283 | 72.048 | 73.097 | -18.56% |

## 1. Sixteen strided rows and twelve columns

Use a 1536 × 7680 field. A visit contains 128 launches of
48,318,382,080 MACs each. The 8×16 control has 92,160 tiles and
2,949,120 milestone words. Check it against the ordinary dense lane
implementation. It uses 166 registers per thread. All three alternative
blocks used 242 registers per thread with no reported spills.

Take row offsets 8i for i in 0…15 and column offsets 64j and 64j+1
for j in 0…5, as seen in the verified reference miner's row
selections. Its field dimensions and depth differ from this experiment.
These row selections do not reveal its implementation.

Each warp computes a 128×48 region using eight M16 fragments and six
N8 fragments per K32. Store A in physical row order. For Bt, physical
row p selects logical row
`384*(p//384) + 8*((p//48)%8) + 64*((p%48)//8) + p%8`.
Keep the existing per-row K64 bank swizzle. Group slabs by the selected
block extent M or N. On each ping-pong phase thread 0 stages 64M and
64N bytes using two bulk copies guarded by one arrival for their sum.
Each lane accumulates 192 signed outputs, reduces them by XOR at each
milestone and stores one word in warp order. Use 128 threads for the two
larger variants and 64 for the smallest one.

For an independent check, give a separate warp one output tile p.
Set t = (p // 32) % 160. For lane l use row
`128*(p//5120) + (p//4)%8 + 8*(l//2)` and the six columns
`384*(t//8) + 8*(t%8) + 2*(p%4) + l%2 + 64*j`.
Use signed DP4A on the unpermuted input, carry the six accumulators
through all 32 milestones and reduce by warp XOR at each one.
All 1,966,080 words per variant agreed. The best layout gained 2.06%
over the same-field control. This difference alone does not establish
a benefit after adding noise, scanning and the changed proof path.

## 2. Joining two 8×16 tiles

Use 1536 × 5120, 192 multiplies and scans per visit. In the first two
alternatives XOR each milestone word with its lane XOR 4 partner
using a full warp shuffle. Only lanes with bit 2 clear store the result.
For logical order write to `(row0//16)*320 + col0//16`. For grid order
use `(blockIdx.y*80+blockIdx.x)*64 + 4*(threadIdx.x//8) + threadIdx.x%4`
and invert the permutation before taking the minimum winning index.
The last variant keeps both original words and joins them at scan time.

Check all 983,040 reduced words per shuffle variant against the XOR
of the corresponding two 8×16 values in the unmodified dense control.
Also check the full transcript for the variants without shuffles.
Set target byte 1 to 4, with all other bytes zero, and sweep seed
byte 0 from 0 to 191 with all other seed bytes zero. All three 16×16
variants agreed on all 192 indices, including 39 misses. Set the target
to zero for timing. Use the fixed-index scan with 128 threads per block
in all modes. Halving the word and digest counts saved about 1.1% here.

## 3. Direct operand loads

Use 1536 × 5120, 96 multiplies per visit and no scan. Prepack both
operands for warp-local vector loads in the order 64-row group, K32,
16-row fragment and lane. A lane reads four uint4 vectors per operand
per K32. Use the pinned [MMA coordinates](../native/include/neuro/mma_layout.hpp)
after the existing compact row permutations. Each Bt vector contains
two N8 fragments. Vary the number of K32 groups loaded before computation,
the requested resident block count and the use of __ldg. All 1,966,080
words in each layout matched the dense control. Even the best direct
variant lost 9.36% against the two-buffer bulk copy. Keep the existing
input layout and launch bounds.
