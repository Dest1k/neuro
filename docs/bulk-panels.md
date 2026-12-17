# Compact panel bulk transfers on SM120

The compact worker still evaluates 61440 tiles per attempt, 8×16×4096
MACs per tile. The sparse A reconstruction, row selection, scan, proof,
job accounting and journal format are unchanged. Only the layout between
noise and matrix multiplication changes. No extra persistent device
allocation is required. CPU packing of Bt temporarily uses another 20 MiB
per cache miss. The normal worker packs it on upload and reuses the device
copy. Switching sparse layout or reclaiming the device invalidates that copy.

For each group of 128 physical rows the next 64 K64 slabs are contiguous.
Within a slab each 16-byte vector has the same bank swizzle as in the
original shared-memory loader. The A noise kernel writes that layout
directly. Bt uses a different row permutation that keeps pairs together.
One thread issues two 8192-byte bulk copies per K64 into alternating
shared buffers. The barrier for each buffer advances once per K128.
All threads wait for the byte count and retire reads of the opposite
buffer before reuse. A two-block stripe covers all twelve row blocks.
The dense path still accepts ordinary row-major inputs.

## Correctness

Run under an exclusive lease on a single SM120 card, from the CUDA build.
The reference probe without timing checks both storage layouts, including
the optional final C store. The historical `--time-launches` interval
still measures dense launches. Use the actual worker for rate comparisons.

```sh
neuro_fullk_probe --host-validation
neuro_noise_probe --device 0 --tall --compact --time
neuro_fullk_probe --device 0 --panel-rows 1536 --panel-cols 5120
neuro_attempt_cuda_bench --compact-reload
```

The Windows RTX 5080 Laptop GPU passed all 93327360 byte comparisons,
including independent decoding of the packed A vectors, remapped rows
and rejection of slot 65. All 7864320 final C elements and 1966080
transcript words matched the CPU oracle. The ten reload cases matched
19660800 words against the dense path. The pinned proof checker passed
66 of 66 captures across the 64-attempt boundary for each of the compact
and wide batch profiles. Both nonbatch reclaim checks also passed.
See [compact reproduction](compact-panel.md) for proof commands.
Linux CTest passed 25 tests and the Windows subset passed 13 tests.

## Dedicated GPU comparison

Windows test.9 uses executable SHA-256
`aa49e43395448e88896fcc9e48b60ad8f5717dd99f41549f30393ea8ebe645bb`.
The test.10 candidate uses
`156adebf107e5d053b03d15d8a4e9e0e624ea72ab7238006468713a0fb5c8ce8`.
Both process the same v3 job at target one using the same physical
RTX 5080 Laptop GPU and unchanged clocks and power policy. One attempt
is 32212254720 MACs. Repeat in the reverse order to reduce thermal bias.
Each invocation has its own profile, ledger, worker process and local
endpoint. Use a single exclusive lease and a bounded process supervisor.

```sh
for path in "$OLD" "$NEW" "$NEW" "$OLD"
do
  python -IB tools/bench_panel_rate.py --miner "$path" --device 0 --compact --batch --seconds 34
done
for path in "$NEW" "$OLD" "$OLD" "$NEW"
do
  python -IB tools/bench_panel_rate.py --miner "$path" --device 0 --compact --batch --seconds 35
done
```

| Order | Test | Timer s | Attempts | Elapsed s | Wall TH/s | Timer TH/s |
|---:|---|---:|---:|---:|---:|---:|
| 1 | 9 | 34 | 71096 | 36.651 | 62.486 | 67.358 |
| 2 | 10 | 34 | 75088 | 34.317 | 70.482 | 71.140 |
| 3 | 10 | 34 | 73600 | 34.317 | 69.086 | 69.730 |
| 4 | 9 | 34 | 73320 | 34.248 | 68.961 | 69.465 |
| 5 | 10 | 35 | 77664 | 36.044 | 69.408 | 71.478 |
| 6 | 9 | 35 | 72402 | 35.278 | 66.109 | 66.635 |
| 7 | 9 | 35 | 74776 | 36.176 | 66.584 | 68.820 |
| 8 | 10 | 35 | 74808 | 36.226 | 66.519 | 68.850 |

Over 138 configured seconds per build the aggregate rates were 68.064
and 70.297 TH/s (+3.28%). Including startup and exit they were 65.983
and 68.848 TH/s (+4.34%). In the last adjacent pair the difference was
below 0.1% over the configured interval and the wall rate slightly
favored test.9. Small samples and uncontrolled clock drift limit the
precision. These figures measure work counts, separate from share counts.

## Equal-target receipt comparison

Repeat the [verified receipts](verified-receipts.md) S1 N1 N2 S2
sequence, with `--compact --batch` on NEURO capture commands and
`--compact` on its two verification commands. Each 62 s window starts
at job delivery. Both miners receive the same synthetic v3 header and
target 2^210. SRBMiner 3.9.2 runs at intensity 31 with CPU disabled.
Their matrix geometries differ. The official checker verifies the
proof for each submitted geometry. A separate cross-run check rejects
repeated solutions, including byte-distinct encodings of the same tile.
Multiple distinct tiles may share a root.

The [timings](bulk-receipts.json) also provide per-run means of NVML
samples taken approximately every 500 ms after the first 12 s. GPU
utilization is the driver's activity reading. It does not measure SM
occupancy. Sample counts, clocks and receipt times distinguish the
measured work from startup and estimation noise.

| Order | Miner | First proof s | Verified | In last 50 s | Activity % | SM MHz | W |
|---:|---|---:|---:|---:|---:|---:|---:|
| 1 | SRBMiner | 13.659 | 65 | 65 | 88.52 | 1674 | 88.35 |
| 2 | NEURO | 2.331 | 56 | 42 | 79.04 | 1520 | 88.07 |
| 3 | NEURO | 0.376 | 65 | 46 | 78.57 | 1510 | 88.99 |
| 4 | SRBMiner | 8.694 | 62 | 57 | 90.87 | 1715 | 87.37 |

All 248 solutions were distinct and verified. NEURO delivered 121 versus
127 in 124 seconds per miner. Excluding the first 12 seconds of each
trial leaves 88 versus 122 in 100 seconds per miner. At 2^46 expected
MACs per solution these imply 61.92 and 85.85 TH/s respectively in the
trimmed intervals. The implied gap is 27.9% of SRBMiner's estimate.
These are noisy solution-based estimates. Neither engine has steady
state guaranteed by a 12 s trim. The first SRBMiner proof in run 1
even falls after the cutoff. The measurements do not establish parity.
No real pool accepted shares from this synthetic endpoint.

## Follow-up diagnostic

The jackpot scan was measured separately on 61440 tiles. A compile-time
unrolled message schedule kept all 491520 digest words identical. Mean
CUDA event intervals over forward and reverse samples of 8192 launches
were 13.32 µs for the existing scan and 11.61 µs with the static schedule.
Even a consistent saving of 1.71 µs would be less than 0.4% of the
approximately 458 µs per completed attempt. The test binary retains
the existing scan.

## Release

The package is `v0.4.0-test.10-e6d4185`. It includes 26 checksummed
files. For a dedicated GPU launch `start-compact.bat`. Use the separate
controlled launcher on a shared GPU. This comparison did not qualify
the new build for vLLM co-location. The earlier [four-card trial](fleet-window.md)
used a different executable and a 1024² profile.

Two 118 s launches of the packaged compact worker used the existing
Kryptex EU TLS profile and a shared durable journal. The pool acknowledged
the only submitted share. Whole-process time includes startup and exit.

| Trial | Jobs | Attempts | Tiles | Found | Sent | Accepted | Rejected | Stale | Lost | Timer TH/s |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 4 | 254416 | 15631319040 | 0 | 0 | 0 | 0 | 0 | 0 | 69.452 |
| 2 | 4 | 253000 | 15544320000 | 1 | 1 | 1 | 0 | 0 | 0 | 69.065 |

Aggregate work was 69.259 TH/s over the configured 236 s and
68.138 TH/s across 239.880 s of process time. One accepted share confirms
interoperation with the pool. It is insufficient to estimate pool income
or a long-term rejection rate.
