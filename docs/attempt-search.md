# Bounded reproducible attempt search

Iteration 7 extends the existing zero-B preparation and host lifecycle to a
finite sequence of attempts within one job generation. The reference CPPminer
checkout remains pinned and unmodified. The root README remains empty.

## Signal and seed contract

The pinned donor's `src/cpu/cp_cpu_worker.cpp::zero_b_prepare_attempt` overwrites
one random A row per attempt and retains all other rows from earlier attempts.
Its production worker obtains each row seed from its CSPRNG. Our bounded search
uses an explicitly reproducible policy instead:

- The root seed is exactly 32 bytes; attempt 0 uses it unchanged.
- For index `i` in 1..63, the row seed is unkeyed BLAKE3 of the concatenation:
  ASCII `neuro/zero-b/row-seed/v1` without a NUL terminator, the 32 root-seed bytes,
  and `i` encoded as four little-endian bytes.
- Signal A and signal Bt initially contain zeroes. For attempt `i`, apply the
  donor's genuine `pearl_fill_random_a_row` for indices 0..i in order. Row
  collisions overwrite the earlier contents of that row; all other rows survive.
  Signal Bt stays zero.
- Commit the resulting signals, derive the existing certificate-specific noise
  seeds and prepare noisy A/Bt using the real donor functions.

`pearl::Request::attempt_index` selects an index in 0..63. Existing callers
continue to select index 0 by default. All historical first-attempt byte and
arithmetic fixtures remain unchanged. `PreparedInput` records the row-seed bytes
and complete mutation-row sequence for diagnosis.

Each call returns the cumulative signal for its attempt index. The process keeps
the keyed matrix tree of signal A and the all-zero Bt commitment; a later attempt
with the same header, root seed, and row count updates only the changed chunks.
A different header, seed, or row count replays from zero. Noisy A is rebuilt
every attempt. Zero-B noisy Bt is reused for the same job key, column count,
certificate binding, and B noise seed; each call still returns the full matrix.
GPU preparation is not overlapped, and no throughput claim is made. Preparation
is bounded by 64 row writes and the existing matrix dimensions.
The fixed replay root seed is synthetic; it is not a live-mining entropy policy.

`native/tests/pearl_prepare_bench.cpp` times attempts 0..63 at 1024x1024.
Ordinary ctest does not run it. On the control VM, three samples with the same
accumulated sink (19124, then 38248, then 57372) were:

| Build | Samples (s) | Median (s) |
|---|---|---|
| Full replay, before the resumed tree | 1.80994, 1.67801, 1.6033 | 1.67801 |
| Resumed keyed tree | 0.579361, 0.43413, 0.429503 | 0.43413 |
| Reused zero-B noisy Bt, paired before | 0.495529, 0.387546, 0.380668 | 0.387546 |
| Reused zero-B noisy Bt | 0.410911, 0.255578, 0.252816 | 0.255578 |

The first ratio, 0.43413/1.67801, is 0.259. The Bt reuse ratio on the paired
run is 0.255578/0.387546 = 0.659. Both binaries of that pair used the same
bench source and the same host clock, and both printed sinks 19124, 38248,
57372. Two earlier pairs that evening had medians 0.522232 to 0.267664 and
0.573999 to 0.256502. The 1.67801 and 0.43413 rows are an earlier, quieter
run; they are not the denominator of the Bt measurement. This is a CPU
preparation interval under whatever else the VM was running. It is not a GPU
kernel time, a hashrate, or a pool share. The CUDA callback skips the Bt
upload when `bt_resident_stamp` still names the resident device buffer.
Dropping the Bt
`resize` on a cache hit forced a fresh allocation and raised the same interval
to 1.58154, 1.85538, and 2.19541 s. That change was not kept. A later run of
the kept binary printed 0.360739, 0.254391, 0.248113 beside the previous
binary at 0.641386, 0.372331, 0.371804, same sinks.

Omitting the returned signal copy was measured and not kept. One pair printed
0.532154, 0.373322, 0.353933 with the signal and 0.29707, 0.305533, 0.194361
without it. The next pair printed 0.356443, 0.2483, 0.211376 with the signal
and 0.29533, 0.189791, 0.254598 without it. The noise sink stayed
19124, 38248, 57372. A full miss over the 8192 jackpot tiles of one
1024x1024 transcript took 0.00107731, 0.0010738, and 0.00107211 s, so tile
hashing is not the preparation cost.

On 2026-12-03 the RTX 5080 Laptop, device 0, ran `neuro_attempt_cuda_bench`.
The interval is host wall time for 1024x1024 attempts 0..63, including
preparation, uploads, one launch, and sync. Three host-fused samples, then
three device-fused samples, one process: 1.0323388, 0.9300919, 0.9513429 s
and 0.4099852, 0.3516495, 0.3744762 s. Medians 0.9513429 s and 0.3744762 s.
Ratio 0.393629. The digest of every transcript word matched. Not a hashrate
and not a pool share. `neuro_noise_probe --time` had already checked the noisy
A bytes and the fused transcript. Its 64-fuse interval was CPU 0.16896,
0.158601, 0.196368 s (median 0.16896) and resident GPU events 0.00390429,
0.00390906, 0.00392733 s (median 0.00390906).

The same bench then ran with `narrow_deferred` on the device-fused path.
Preparation no longer returns the full signal, the zero signal Bt, noisy A,
or noisy Bt on a steady attempt. One changed signal row is 4096 bytes. The
RTX 5080 Laptop, device 0, same interval and the same sink 115964217495:
host-fused 0.9765677, 0.8270867, 0.8896661 s (median 0.8896661) and
device-fused 0.0793074, 0.0906244, 0.0761079 s (median 0.0793074). Ratio
against this run's host median 0.089143. Ratio against the previous
device-fused median 0.3744762 s is 0.211782. Every transcript word matched.
Not a hashrate and not a pool share. Power was not sampled. Relative spread
of the device samples is 0.183041. The host-fused path still returns the
full matrices, so its movement from 0.9513429 s is not attributed to this cut.

A second run of that binary split the same wall clock. Device-fused wall
times were 0.0832101, 0.0819474, and 0.0855556 s, inside the previous
device spread. Prepare was 0.0071091, 0.0074002, and 0.0078823 s.
`compute_cuda` was 0.0554202, 0.0533253, and 0.0549585 s. Medians
0.0832101, 0.0074002, and 0.0549585 s. The keyed signal commitment is
not the remaining device-path cost. The transcript download inside
`compute_cuda` is. The bench then folds every downloaded word; that fold
is outside `compute_seconds` and is not the miner's jackpot scan. Same
sink, digests equal. Not a hashrate. Power was not sampled. SRBMiner was
restored by the lease.

The miss path now scans the jackpot on the device. A miss returns a 4-byte
index and does not value-initialize or download the transcript. A hit still
downloads the full transcript, and the CPU `evaluate_tile` check must meet
the scaled target before proof. On the RTX 5080 Laptop, device 0, one host
download and one device download in the same process kept sink 115964217495
and equal transcript digests. Before the next compute, the device scan of
that attempt-0 transcript matched the CPU first tile for bound 0xFF (tile 0),
bound 0x00 (index -1), and bounds built from the hashes of tiles 0, 17, 100,
and 8191. Three following device-jackpot misses used an all-zero bound and
empty transcripts. Wall times were 0.0138861, 0.0235494, and 0.0241966 s.
Prepare was 0.0010654, 0.0099433, and 0.0099834 s. `compute_cuda` was
0.0127941, 0.0133523, and 0.0139338 s. Medians 0.0235494, 0.0099433, and
0.0133523 s. The first prepare is shorter because the audit had just prepared
that same attempt; the median sample replays from attempt 0. Wall-median
ratio against the previous device-fused median 0.0793074 s is 0.296938.
Compute-median ratio against 0.0549585 s is 0.242952. Relative spread of the
three wall samples is 0.437824, and of `compute_cuda` is 0.085356. Not a
hashrate and not a pool share. Power was not sampled. SRBMiner was restored
by the lease.

A captured CUDA graph of that steady miss did not beat the interval. The
graph held the device fuse, the product, the jackpot clear and scan, and the
4-byte index copy. The changed row and the seed, label, and bound stayed
outside it. On the RTX 5080 Laptop, device 0, the same bench kept sink
115964217495 and equal download digests. The direct attempt-0 audit still
matched, including hard_index -1. An untimed graph pass hit tile 0 for bound
0xFF and matched all 64 transcript digests. Three timed all-zero misses used
empty transcripts and sink 8538. Wall times were 0.0239742, 0.0240226, and
0.0239557 s. Prepare was 0.00958, 0.0098022, and 0.0095504 s. `compute_cuda`
was 0.0141724, 0.0138913, and 0.0141711 s. Medians 0.0239742, 0.00958, and
0.0141711 s. Wall-median ratio against 0.0235494 s is 1.01804. Compute-median
ratio against 0.0133523 s is 1.06132. The graph was exact and slower, so it
was not kept. Not a hashrate and not a pool share. Power was not sampled.
SRBMiner was restored by the lease.

CUDA events on the kept path, summed over one later 64-attempt miss, put
0.005525824 s in the device fuse, 0.006415551 s in the product, and
0.001285312 s in the jackpot scan. That sample's `compute_cuda` was
0.0147432 s. The scan is the small term. Not a hashrate. Power was not
sampled. SRBMiner was restored by the lease.

The four keyed blocks of a rank-128 noise row now run on four threads.
Thread 0 previously hashed them one after another. On the RTX 5080 Laptop,
device 0, the same bench kept sink 115964217495 and equal transcript digests.
The attempt-0 audit still matched, including hard_index -1. Three all-zero
misses used empty transcripts and sink 8538. Wall times were 0.0126314,
0.0196298, and 0.0197371 s. Prepare was 0.0009756, 0.007882, and 0.0078556 s.
`compute_cuda` was 0.0116252, 0.0115632, and 0.0116923 s. Medians 0.0196298,
0.0078556, and 0.0116252 s. Wall-median ratio against 0.0235494 s is 0.83356.
Compute-median ratio against 0.0133523 s is 0.87065. The prepare median moved
from 0.0099433 s; that movement is not attributed to the kernel. Relative
spread of the three wall samples is 0.36199, and of `compute_cuda` is
0.011105. Not a hashrate and not a pool share. Power was not sampled.
SRBMiner was restored by the lease.

The rank-128 row hash and the 4096-wide add are now separate kernels.
Each of the 4096 keyed blocks runs on its own thread, in 64-thread blocks
so the 128 warps spread across the SMs, and the add keeps the old
one-block-per-row loop. The uniform bytes are caller-owned scratch of
`rows * rank`. On the RTX 5080 Laptop, device 0, the noise probe matched
the donor noisy A on 128x128 and on 1024x1024 attempts 0 and 7. The same
bench kept sink 115964217495 and equal transcript digests. The attempt-0
audit still matched, including hard_index -1. Three all-zero misses used
empty transcripts and sink 8538. Wall times were 0.0113291, 0.0196385, and
0.0197814 s. Prepare was 0.0010277, 0.008613, and 0.0085466 s.
`compute_cuda` was 0.0102718, 0.0108018, and 0.0110005 s. Medians
0.0196385, 0.0085466, and 0.0108018 s. Wall-median ratio against 0.0196298 s
is 1.00044. Compute-median ratio against 0.0116252 s is 0.92917. The new
worst compute, 0.0110005 s, is below the previous best, 0.0115632 s. The
wall median did not move; the prepare median moved from 0.0078556 s and
that movement is not attributed to the kernel. Relative spread of the
three wall samples is 0.43039, and of `compute_cuda` is 0.067461. Not a
hashrate and not a pool share. Power was not sampled. SRBMiner was restored
by the lease.

A 64-thread jackpot scan did not beat the 256-thread scan. The 8192 tile
hashes were spread across the SMs instead of covering about half of them.
On the RTX 5080 Laptop, device 0, the same bench kept sink 115964217495 and
equal transcript digests. The attempt-0 audit still matched, including
hard_index -1. Three all-zero misses used empty transcripts and sink 8538.
Wall times were 0.0118738, 0.0193355, and 0.0178746 s. Prepare was 0.001007,
0.0081762, and 0.0071565 s. `compute_cuda` was 0.0108436, 0.0109834, and
0.0105323 s. Medians 0.0178746, 0.0071565, and 0.0108436 s. Wall-median
ratio against 0.0196385 s is 0.91018. Compute-median ratio against
0.0108018 s is 1.00387. The compute samples sit inside the previous range,
so the lower wall median is the prepare move, not the scan. The 256-thread
launch was kept. Not a hashrate and not a pool share. Power was not sampled.
SRBMiner was restored by the lease.

Register-only keyed BLAKE3 did not beat that split. The seven rounds and the
jackpot fold used constant word indices, so the 64-byte message no longer
needed local memory. cuobjdump of the RTX 5080 bench showed STACK 0 and
LOCAL 0: `fuse_uniform_kernel` REG 31, `fuse_pairs_kernel` REG 38,
`jackpot_scan_kernel` REG 48. The kept kernels were REG 40, 40, and 44 with
STACK 64. Host `neuro_noise_row_test` passed 8192 digests, 128 rows, and
1024 matrix rows, and `neuro_jackpot_test` passed 398 checks. On device 0
the noise probe matched the donor noisy A, compared 9441280. The same bench
kept sink 115964217495 and equal transcript digests. The attempt-0 audit
still matched, including hard_index -1. Three all-zero misses used empty
transcripts and sink 8538. Wall times were 0.0158202, 0.0228143, and
0.0254222 s. Prepare was 0.0009692, 0.0120223, and 0.0118075 s.
`compute_cuda` was 0.0148316, 0.0105409, and 0.0133356 s. Medians
0.0228143, 0.0118075, and 0.0133356 s. Wall-median ratio against 0.0196385 s
is 1.16171. Compute-median ratio against 0.0108018 s is 1.23457. The
compute median is 0.0025338 s slower. Relative spread of the three wall
samples is 0.42088, and of `compute_cuda` is 0.32175. The unrolled kernels
were not kept. Not a hashrate and not a pool share. Power was not sampled.
SRBMiner was restored by the lease.

One later 64-attempt miss on those kept kernels recorded CUDA events around
the fuse, the staged product, and the jackpot. The events summed to
0.004502752 s, 0.006884352 s, and 0.002156704 s. Each event can include the
host gap before its launch, because every attempt synchronizes before the
next one. Host `compute_cuda` for that instrumented sample was 0.0160461 s.
The events are not a new median.
The same run's three untimed misses stayed on the kept kernels: wall
0.0119691, 0.0188477, and 0.0228385 s, `compute_cuda` 0.0110403, 0.0097973,
and 0.0124621 s. Medians 0.0188477 s and 0.0110403 s. Compute-median ratio
against 0.0108018 s is 1.02208. Download sink 115964217495, transcripts
equal, hard_index -1, miss sink 8538. Not a hashrate and not a pool share.
Power was not sampled. SRBMiner was restored by the lease.

Overlapping the pairs kernel with the uniform kernel did not beat that split.
The 512 keyed pair hashes ran on a second non-blocking stream while the 4096
uniform hashes ran on the main stream. The main stream waited on a
disable-timing event before the apply kernel. The noise probe still uses the
one-stream overload and matched the donor noisy A, compared 9441280. The bench
mining path is the overlapped one. It kept sink 115964217495 and equal
transcript digests. The attempt-0 audit still matched, including hard_index
-1. Three all-zero misses used empty transcripts and sink 8538. Wall times
were 0.0113888, 0.017501, and 0.0191101 s. Prepare was 0.0006326, 0.0063329,
and 0.0078336 s. `compute_cuda` was 0.0107397, 0.0110309, and 0.0110699 s.
Medians 0.017501, 0.0063329, and 0.0110309 s. Wall-median ratio against
0.0196385 s is 0.89116. Compute-median ratio against 0.0108018 s is 1.02121.
The compute median is 0.0002291 s slower, and the new best compute, 0.0107397
s, is above the previous best, 0.0102718 s. The lower wall median is the
prepare move from 0.0085466 s, not the extra stream. Relative spread of the
three wall samples is 0.44119, and of `compute_cuda` is 0.02993. The second
stream was not kept. Not a hashrate and not a pool share. Power was not
sampled. SRBMiner was restored by the lease.

The 512 pair hashes now run on the first threads of the uniform kernel, and
the separate pairs launch is gone. On the RTX 5080 Laptop, device 0, the
noise probe matched the donor noisy A, compared 9441280. The same bench kept
sink 115964217495 and equal transcript digests. The attempt-0 audit still
matched, including hard_index -1. Three all-zero misses used empty
transcripts and sink 8538. Wall times were 0.009512, 0.0164989, and
0.0174272 s. Prepare was 0.0007222, 0.0069359, and 0.0070191 s.
`compute_cuda` was 0.0087774, 0.0093881, and 0.0102521 s. Medians 0.0164989,
0.0069359, and 0.0093881 s. Wall-median ratio against 0.0196385 s is 0.84013.
Compute-median ratio against 0.0108018 s is 0.86912. The compute median is
0.0014137 s faster. The new worst compute, 0.0102521 s, is below the previous
best, 0.0102718 s. Relative spread of the three wall samples is 0.47974, and
of `compute_cuda` is 0.15708. The prepare median moved from 0.0085466 s and
that movement is not attributed to the kernel. Not a hashrate and not a pool
share. Power was not sampled. SRBMiner was restored by the lease.

Pipelining the next milestone's global load under the current MMA did not
beat that fold. The first panel is staged as before. Each later panel is
loaded into registers during the MMA and published to the same shared buffer
only after the math barrier. cuobjdump of the RTX 5080 bench stayed at REG
40, STACK 0, SHARED 19456, LOCAL 0, so the block count did not change. SASS
placed `LDG.E.128` between `IMMA` instructions and `STS.128` after the math
barrier. On device 0 the noise probe matched the donor noisy A, compared
9441280. The same bench kept sink 115964217495 and equal transcript digests.
The attempt-0 audit still matched, including hard_index -1. Three all-zero
misses used empty transcripts and sink 8538. Wall times were 0.0109365,
0.0203663, and 0.022638 s. Prepare was 0.0011113, 0.0101907, and 0.011647 s.
`compute_cuda` was 0.0097948, 0.0099416, and 0.0106625 s. Medians 0.0203663,
0.0101907, and 0.0099416 s. Wall-median ratio against 0.0164989 s is 1.23441.
Compute-median ratio against 0.0093881 s is 1.05896. The compute median is
0.0005535 s slower, and the new best compute, 0.0097948 s, is above the
previous median. Relative spread of the three wall samples is 0.57455, and
of `compute_cuda` is 0.08728. The prepare median moved from 0.0069359 s and
that movement is not attributed to the kernel. The pipelined loads were not
kept. Not a hashrate and not a pool share. Power was not sampled. SRBMiner
was restored by the lease.

Deferring the transcript stores out of the K loop did not beat that fold.
Lane 0 of each warp writes the two milestone words to a 4096-byte shared
buffer and flushes them after the loop. cuobjdump of the RTX 5080 bench
was REG 44, STACK 0, SHARED 23552, LOCAL 0. Register use rose from 40 to
44, so the staged block dropped from 3 resident blocks to 2. SASS kept the
panel load, the math barrier, and a shared store of the two words inside
the K loop. The global transcript stores moved to a later loop. On device
0 the noise probe matched the donor noisy A, compared 9441280. The same
bench kept sink 115964217495 and equal transcript digests. The attempt-0
audit still matched, including hard_index -1. Three all-zero misses used
empty transcripts and sink 8538. Wall times were 0.0103385, 0.0187553, and
0.0186641 s. Prepare was 0.0007368, 0.0079723, and 0.0078745 s.
`compute_cuda` was 0.0095897, 0.0106393, and 0.0106071 s. Medians
0.0186641, 0.0078745, and 0.0106071 s. Wall-median ratio against
0.0164989 s is 1.13123. Compute-median ratio against 0.0093881 s is
1.12985. The compute median is 0.001219 s slower, and the new best
compute, 0.0095897 s, is above the previous best, 0.0087774 s. Relative
spread of the three wall samples is 0.45096, and of `compute_cuda` is
0.09895. The prepare median moved from 0.0069359 s and that movement is
not attributed to the kernel. The deferred stores were not kept. Not a
hashrate and not a pool share. Power was not sampled. SRBMiner was
restored by the lease.

Capping that deferred-store kernel at three resident blocks did not beat
the fold either. `__launch_bounds__(512, 3)` brought the cubin back to
REG 40, STACK 8, SHARED 23552, LOCAL 0. The eight stack bytes are two
registers saved before the K loop and reloaded only for the flush. The K
loop itself has no local spill. SASS still stores the milestone words to
shared, then hits the loop barrier, and the transcript `STG.E` stays
after the loop. On device 0 the noise probe matched the donor noisy A,
compared 9441280. The same bench kept sink 115964217495 and equal
transcript digests. The attempt-0 audit still matched, including
hard_index -1. Three all-zero misses used empty transcripts and sink
8538. Wall times were 0.0115212, 0.0213557, and 0.0185853 s. Prepare was
0.0006603, 0.0068965, and 0.0074811 s. `compute_cuda` was 0.0108486,
0.0143047, and 0.010941 s. Medians 0.0185853, 0.0068965, and 0.010941 s.
Wall-median ratio against 0.0164989 s is 1.12646. Compute-median ratio
against 0.0093881 s is 1.16541. The compute median is 0.0015529 s
slower, and the new best compute, 0.0108486 s, is above the previous
best, 0.0087774 s. Relative spread of the three wall samples is 0.52915,
and of `compute_cuda` is 0.31589. The prepare median moved from
0.0069359 s and that movement is not attributed to the kernel. The
capped deferred stores were not kept. Not a hashrate and not a pool
share. Power was not sampled. SRBMiner was restored by the lease.

A 16x32 warp on the staged ldmatrix kernel did not beat that fold.
Each warp owns two adjacent 16-column groups, so one A ldmatrix feeds
four IMMA instructions. The block stays 64x64 and drops from 512
threads to 256; each thread stages two uint4s.
`__launch_bounds__(256, 5)` kept five blocks in the register file.
cuobjdump of the RTX 5080 bench was REG 48, STACK 24, SHARED 19456,
LOCAL 0. The kept kernel is REG 40, STACK 0, SHARED 19456, three
512-thread blocks. On device 0 the noise probe matched the donor
noisy A, compared 9441280. The same bench kept sink 115964217495 and
equal transcript digests. The attempt-0 audit still matched, including
hard_index -1. Three all-zero misses used empty transcripts and sink
8538. Wall times were 0.0125149, 0.0209498, and 0.0221572 s. Prepare
was 0.0010019, 0.0082319, and 0.0089182 s. `compute_cuda` was
0.0114763, 0.0125231, and 0.0129239 s. Medians 0.0209498, 0.0082319,
and 0.0125231 s. Wall-median ratio against 0.0164989 s is 1.26977.
Compute-median ratio against 0.0093881 s is 1.33393. The compute
median is 0.003135 s slower, and the new best compute, 0.0114763 s,
is above the previous best, 0.0087774 s. Relative spread of the three
wall samples is 0.46026, and of `compute_cuda` is 0.11559. The
prepare median moved from 0.0069359 s and that movement is not
attributed to the kernel. The wider warp was not kept. Not a hashrate
and not a pool share. Power was not sampled. SRBMiner was not running
and was not started.

A 64x128 staged tile on the ldmatrix kernel did not beat the kept
panel. Each warp owns 32 columns. cuobjdump of that cubin was REG 64,
STACK 0, SHARED 28672, LOCAL 0. The kept kernel is REG 40, STACK 0,
SHARED 19456, three 512-thread blocks. `__launch_bounds__(512, 2)`
allowed 64 registers and ptxas used all 64, so occupancy fell from 3
to 2. The fullk probe matched at 128 and at 1024, including final C.
Sixty-four queued launches on the panel interval took 0.007141280 s
against the kept 0.005669696 s. The ratio is 1.25955. The wider tile
was not kept. Not a hashrate and not a pool share. Power was not
sampled. SRBMiner was not running and was not started.

Overlapping prepare with the GPU did not move the jackpot wall. A
same-thread `cudaEventQuery` returned `cudaErrorNotReady`. Sixty-four
queries summed 0.000738 s and did not submit the WDDM buffer, so the
wall stayed prepare plus compute. A side thread blocked in
`cudaEventSynchronize` did not run until the caller yielded. Gating a
worker on an atomic arm still left the GPU tail in the wall. The
overlap was not kept. `run_attempt` stays one claim, one prepare, and
one compute.

The full keyed signal tree now uses the official BLAKE3 C intrinsics.
x86 builds compile the SSE2, SSE4.1, AVX2, and AVX512 sources and
dispatch by CPUID. The portable compress stays in the library. There
is no assembly and no TBB. A rebuild of at least 512 exact 1024-byte
chunks calls `blake3_hash_many` from three workers plus the caller,
then `pearl_matrix_hash_from_cvs`. The donor still owns the parents,
the root, and the incremental row update. Smaller matrices, and
lengths that are not a multiple of 1024, stay on
`pearl_matrix_hash_digest`. The pool is capped at four threads. The
steady four-chunk update is unchanged. The submodule checkout stays
pinned. `neuro_attempt_cuda_bench` with no arguments is still the
published protocol. The argument `jackpot` skips host_fused and
device_fused and is not the comparison below.

On device 0, SRBMiner was not running and was not started, so the GPU
was colder than the kept samples. The noise probe matched the donor
noisy A, compared 9441280. Two default full-protocol runs kept sink
115964217495 and equal transcript digests. The attempt-0 audit still
matched, including hard_index -1. Three all-zero misses used empty
transcripts and sink 8538. Both runs include host_fused before the
miss samples.

First run. Wall times were 0.0116015, 0.0147836, and 0.014939 s.
Prepare was 0.0007711, 0.0031799, and 0.0023165 s. `compute_cuda` was
0.0107966, 0.011434, and 0.0123462 s. Medians 0.0147836, 0.0023165,
and 0.011434 s. Wall-median ratio against 0.0164989 s is 0.89604.
Prepare-median ratio against 0.0069359 s is 0.33399. Compute-median
ratio against 0.0093881 s is 1.21792. The wall median is 0.0017153 s
faster. The compute median is 0.0020459 s slower, and the new best
compute, 0.0107966 s, is above the previous best, 0.0087774 s.
Relative spread of the three wall samples is 0.22576, and of
`compute_cuda` is 0.13553. Sample 0 prepare is short because the audit
had just prepared that attempt. The steady walls, 0.0147836 s and
0.014939 s, are both under 0.0164989 s.

Second run, same binary. Wall times were 0.0135572, 0.0150684, and
0.0149599 s. Prepare was 0.0011397, 0.0029039, and 0.0025953 s.
`compute_cuda` was 0.0123761, 0.0119622, and 0.0121059 s. Medians
0.0149599, 0.0025953, and 0.0121059 s. Wall-median ratio against
0.0164989 s is 0.90672. Prepare-median ratio against 0.0069359 s is
0.37418. Compute-median ratio against 0.0093881 s is 1.28949. The
wall median is 0.001539 s faster. The compute median is 0.0027178 s
slower. Relative spread of the three wall samples is 0.10102, and of
`compute_cuda` is 0.03419. The worst steady wall is 0.0150684 s.

The kernel was not changed. The wall move is the prepare move. The
compute samples are slower than the kept median, which was taken while
SRBMiner held the GPU. Not a hashrate and not a pool share. Power was
not sampled.

The fed6515 kernel stays the verified fast path used by `neuro-miner`
when CUDA is enabled. No later warm-card remeasurement was taken.
SRBMiner was stopped and is not started for this package, and power,
clocks, TDR and the driver stay unchanged. The rejected 16×32 warp,
64×128 tile, deferred stores and WDDM overlap have no new reason. The
wall improvement on the cold card is the CPU prepare improvement.
Compute did not beat the kept median.

## Pausing compute

`suspend_compute` / `resume_compute` in `native/host/compute_suspend.cpp` stop
the miner from taking the next attempt and from launching another CUDA call.
The process stays up. No CUDA context is reset, and the consumed attempt prefix
in the Coordinator is not rewritten. An attempt that has already passed
`await_compute_slot` runs to the end of its `ComputeLease`; the release hook
then frees the resident device matrices and keeps the stream. The next call
allocates those matrices again. This is the miner-side pause used so inference
can take the GPU. It is not a device-management platform and it does not stop
or restore SRBMiner; that remains the separate GPU lease.

`run_attempt` waits before it claims an index. A pause between attempts
therefore does not consume an index. A pause that arrives during preparation
holds the already claimed index until resume, then that same attempt computes.

## Immutable work and attempt identity

`Coordinator::publish` still owns an immutable complete job snapshot: connection,
job ID, all header bytes, target, certificate version, shape and encoding. Exact
duplicates retain the generation and do not reset its search sequence.

`run_attempt(job_ticket, root_seed, index, compute, checkpoint)` requires indices
starting at zero and increasing by one. The first claimed attempt pins the root
seed for that generation. A skipped/repeated index, a changed root seed, an
out-of-range index or another in-flight attempt returns an error before another
arithmetic call. An invalid pre-claim request does not consume the next index.
A claimed index remains consumed after a computation/proof error.

Execution tickets own an immutable `AttemptIdentity` containing the root seed
and index. Preparation reads this captured seed, not the caller's later mutable
variable. The verified-result seal binds the share to this owned identity and
the full job ticket. Changing a public result's root seed, index or generation
cannot turn it into another submit permission.

Each attempt can invoke its bounded sink once, including a failed or throwing
sink. Different verified attempts of the same job can each be submitted.
Publication, invalidation and handoff remain serialized. A replacement job or
connection invalidates earlier attempts at every existing checkpoint. The
in-memory coordinator starts its sequence at zero unless a durable consumed
prefix is restored into that fresh generation. A backend exception remains an error even if the job
was concurrently invalidated; the TCP client stops rather than reusing that
failed arithmetic worker.

The base coordinator guarantee is local to one lifetime. Iteration 8 adds an
optional durable journal around it: `docs/search-recovery.md` specifies saved
work/seed/progress, interrupted computation and uncertain sends. Recovery
requires fresh authorization/notify and never automatically resubmits an
unacknowledged attempt. Gzip negotiation changes retain the consumed prefix.

## Bounded TCP execution

The loopback client's default remains one attempt per generation. New options:

| Option | Contract |
|---|---|
| `--max-attempts N` | 1..64 attempts per generation; default 1 |
| `--stop-on-attempt-limit 1` | Explicitly finish with `reason: attempt_limit` after the sequence is exhausted and no response remains pending |
| `--pause-attempt-index I` | Select the attempt for a deliberate cancellation checkpoint; requires the existing pause stage/job options |
| `--journal PATH` | Persist the finite search and response outcomes; preserve this path, peer scope and root seed across restart |

There is one arithmetic worker and at most one pending submission. A miss
advances to the next index. After a found proof, the client processes its exact
ACK/rejection before starting the next attempt. Existing response timeouts,
connection limits and the overall wall-clock deadline still bound the run.
Without the explicit stop option, an exhausted generation waits for new work
within that same deadline. This preserves the earlier rejection/replacement
replay behavior.

Reports include the root seed, derivation policy, per-generation attempt cap,
started/finished attempt counts and generation/index identity on proof and
response events. `attempt_limit` means the requested finite search finished;
it is not evidence of a discovered or accepted share. Accepted/rejected/lost
responses remain separate counters.

## Independent evidence

`tools/generate_attempt_fixtures.py` calls no native implementation or verifier.
It uses the pinned Python BLAKE3 binding, the existing independently implemented
signal/noise formulas and scalar integer matrix arithmetic. It preserves the
historical attempt-0 fingerprints and produces `attempt_manifest.json` and
`attempt_golden.hpp` under `native/fixtures/`. Checking is the default; `--write`
is an explicit fixture update.

The fixed corpus contains attempts 0..7, the first repeated-row case at index 24,
the final allowed index 63 and attempt 0 after changing header byte 75. It checks
row seeds, all mutation rows, complete signal/noisy-matrix hashes, commitments,
noise seeds, every transcript word and every final matrix cell through their
independently generated fingerprints.

A compact synthetic target is deliberately selected from the independent
jackpots to produce seven actual misses followed by a real winner at attempt 7.
That selected fixture demonstrates continuation and exact correctness; its
success frequency is not an estimate for network difficulty or mining revenue.

The native `neuro_attempt_search` test additionally exercises duplicate work,
root-seed capture, skipped/repeated indices, per-attempt handoff, forged identity,
byte-identical reproduction, cancellation during the second attempt, a new-job
restart, concurrent-call exclusion and failure of one attempt's sink.

Four additional actual TCP scenarios complement the previous 15:

| Scenario | Observation required |
|---|---|
| `multi_attempt` | Three distinct proof payloads and signal commitments under one generation, each independently verified |
| `miss_then_found` | Seven full-tile misses followed by attempt 7's independently predicted proof |
| `attempt_limit` | Three real misses, zero submissions and explicit bounded completion |
| `cancel_later_attempt` | First proof acknowledged, second attempt cancelled after arithmetic, replacement job restarts at zero |

The peer obtains expected attempt identities from its own issued-job ledger and
independent fixture. It compares the actual proof's authenticated Merkle roots
and selected rows with that expected attempt before invoking the separately
pinned official verifier. A native event claiming a later index cannot relabel
an earlier valid proof.

## Commands and limits

After the genuine Rust proof build and CMake proof configuration:

```sh
cmake --build build/proof-cmake --parallel 4
ctest --test-dir build/proof-cmake --output-on-failure
python tools/replay_pool.py --output artifacts/pool-replay.json
python tools/generate_attempt_fixtures.py --check
```

Fixture checking requires the existing hash-locked Python fixture environment;
it is separate from the runtime miner dependency set. The Windows entrypoint
runs the same native and TCP gates. The CUDA-linked host uses the same attempt
and proof coordination with its existing CUDA compute callback.

Actual GPU execution, owner-host SSH, sustained mining, large-panel operation,
performance optimization and live-pool acceptance each need their own observed
results. The attempt implementation does not replace those future checks.
