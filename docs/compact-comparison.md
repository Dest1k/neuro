# Test.20 and SRBMiner on the RTX 5080 Laptop GPU

The [test.20 Windows package](controlled-compact.md#packaged-worker-verification)
and SRBMiner-MULTI 3.9.2 each ran twice on the same laptop, using
NVIDIA driver 617.14. All 503 submissions inside the four measured
windows were distinct by matrix commitments and selected rows. Each
passed the pinned independent checker twice. The miner processes used
a private loopback peer with the same v3 job and target 2^210.
The [capture summaries](compact-comparison.json) include hashes,
receipt times, controller-free attempt counts and device telemetry.

## Valid submissions

| Miner | First s | All | Three steady 30 s bins | Steady | All A roots | GPU % | SM MHz | W | °C | Samples |
|---|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|
| SRBMiner | 10.7472 | 131 | 39 / 40 / 39 | 118 | 85 | 91.58 | 1626.96 | 83.93 | 71.07 | 178 |
| NEURO | 2.4347 | 121 | 38 / 28 / 31 | 97 | 121 | 92.07 | 1577.89 | 89.97 | 75.18 | 179 |
| NEURO | 2.1309 | 124 | 37 / 33 / 31 | 101 | 124 | 91.83 | 1613.89 | 94.03 | 77.99 | 178 |
| SRBMiner | 11.8645 | 127 | 37 / 37 / 41 | 115 | 84 | 91.22 | 1660.41 | 91.08 | 78.56 | 178 |

The first 20 s of every capture were excluded from the steady rate.
In 180 steady seconds each, NEURO delivered 198 solutions (1.100/s) and
SRBMiner 233 (1.294/s). NEURO trailed by 15.0%. The full 220 seconds
per miner yielded 245 versus 258, a smaller 5.0% deficit partly because
SRBMiner took over 10 s to deliver its first result in both runs.

With [test.18](queue-delivery.md#srbminer-and-test18-on-the-same-laptop)
the steady counts were 199 and 273. The change in SRBMiner's count
accounts for the narrower gap. Two trials per miner and random arrivals
do not establish an improvement between NEURO versions. Neither run
demonstrates parity.

## Completed arithmetic

| NEURO trial | Start s | End s | Attempts between samples | TMAC/s |
|---|---:|---:|---:|---:|
| 1 | 20.028264 | 109.998121 | 223200 | 79.91316 |
| 2 | 20.045051 | 109.998223 | 225408 | 80.71866 |

Each completed compact attempt covers 61,440 tiles and 32,212,254,720
MACs. Both narrow sampling windows together cover 448,608 attempts.
At this target, each valid result represents approximately 2^46 MACs
of expected work. That gives about 205.36 expected results, compared
with 198 observed over the full steady intervals. Applying the same
estimate to both miners gives 77.41 and 91.09 TMAC/s from receipts.
Only NEURO provided the separate counted-work trace above. No SRBMiner
console rate or Kryptex credit enters this calculation. The separate
[public pool check](controlled-compact.md#live-delivery-and-holds-on-kryptex-eu)
exercised the controller, while these measurements used standalone batch.

## Reproduction

Follow the [paired procedure](queue-delivery.md#srbminer-and-test18-on-the-same-laptop).
Check all 29 package hashes and both binaries. Preserve the existing
power, clock and display policy. Use the same physical GPU exclusively
under a bounded supervisor, with fresh directories, profiles and
journals. Keep SRBMiner at intensity 31 with CPU disabled. Run the
packaged NEURO executable with `--compact --batch --progress`. To get
the additional counters, append `--progress` only to NEURO's command
in a local copy of `tools/capture_panel_receipts.py`. Redirect that
worker's stdout to an empty temporary file, keeping the other streams
and the entire peer protocol unchanged.

* Measure 110 seconds from the successful notification write. Sample
  NVML at 500 ms intervals from a separate thread in the same process.
  Keep [20, 110) for the means and steady rates. The three bin edges
  inside the window start at 20, 50 and 80 seconds.
* For each `NPROG1` line subtract the notification time on the same
  Windows performance clock from the first field in nanoseconds.
  Divide the second field by 61,440. Use the difference between the
  first and last samples inside the steady window. The final process
  counters include the post-cutoff drain. Only receipt timestamps
  inside the capture windows count for the comparison.
* Use `tools/verify_panel_receipts.py` with `--compact` for the
  two NEURO captures. Verify both SRBMiner captures with the same
  checker and no shape override. Check the union of all four sets
  of solutions for duplicates. Keep multiple verified tiles sharing
  an A commitment. The raw proofs remain outside Git.

This is a short test on a shared laptop CPU. Local development work
included a CPU build and preparation checks during the first NEURO
capture. CPU contention was not controlled. The peer validates and
stores each compressed proof before sending its local acknowledgment.
SRBMiner sends larger proofs, which may affect acknowledgment latency.
The target produces far more submissions per second than the owner's
usual pool difficulty.

## Spread of the reference results

The same fixed header, target, reference checker, laptop model and
SRBMiner version appear in four comparisons. Sum the SRBMiner
`time_s` entries in [20, 110) for each trial. The local v3 peer
runs use intensity 31 with CPU disabled.

| Paired NEURO version | SRBMiner first 90 s steady | SRBMiner second 90 s steady | Pair estimate TH/s |
|---|---:|---:|---:|
| [Test.12](compact-checkpoint-receipts.json) | 147 | 147 | 114.94 |
| [Test.15](verified-share-cost-receipts.json) | 122 | 128 | 97.73 |
| [Test.18](queue-comparison.json) | 131 | 142 | 106.73 |
| [Test.20](compact-comparison.json) | 118 | 115 | 91.09 |

The four sets contain 1,050 verified SRBMiner solutions in 720
steady seconds. At approximately 2^46 MACs per result the pooled
estimate is 102.62 TH/s. This gives context for planning further
work. Sampling noise, clocks, temperature and background CPU activity
can differ across the runs. Earlier records identify the SRBMiner
version without recording its executable digest. Compare a new
candidate to contemporaneous reference runs before drawing a conclusion.
