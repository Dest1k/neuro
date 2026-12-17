# Verified-share processing after test.14

## Checkpoint cost after an early hit

The compact worker reserves up to 32 slots before each scan. A found
share, send intent or response replaces speculative coverage with a
snapshot of the real prefix. Previously the worker then wrote the entire
checkpoint again for every remaining miss. If the first attempt won
that could cost another 31 synchronous file replacements.

The new worker tracks which real slots were reserved as a group. When
speculative coverage is gone, it can defer a grouped miss if another
grouped slot in that series is still running. All those reservations
already exist on disk. A crash consumes in-flight slots as interrupted.
The last completion after loss of coverage publishes the settled state,
and a disconnect flushes pending misses. A later reserve must still
obtain its own coverage. Neither the file format nor the maximum window
of 512 consumed attempts changes. The flags are process-local.

Found shares, intent before sending, ACK, rejection, uncertainty, discard,
error and cancellation retain their synchronous writes. The production
worker uses one ledger writer under its existing mutex. It does not hand
proofs to a second verification thread.

### Reproduction

Build the CPU-only target `neuro_miner_ledger_test` in Release mode and
run it with no arguments first. For the timing control, build the same
test driver in a separate tree against the test.14 ledger at c0b8ba2.
Only use the timing option there. Its normal tests detect the old
behavior at the first intermediate miss. Run the new and control test
binaries with `--time-hit-tail` in the order shown below. This generates
a fresh temporary checkpoint for each observation. It measures only the
remaining misses after the hit has been recorded, sent and acknowledged
in the ledger. It does not contact a pool, run CUDA or build proofs.

Windows x64, same laptop and temporary volume. Each entry is the median
of nine observations in milliseconds. One run leaves 31, 16 or one
already reserved miss to complete according to the zero-based hit index.

| Order | Ledger | Hit 0 | Hit 15 | Hit 30 |
|---:|---|---:|---:|---:|
| 1 | New | 0.973 | 1.070 | 1.081 |
| 2 | Test.14 | 30.866 | 15.240 | 0.774 |
| 3 | Test.14 | 28.361 | 15.974 | 0.821 |
| 4 | New | 1.131 | 0.995 | 0.998 |

The single remaining miss still costs a write. The benefit is largest
when a share arrives early in a group. Under normal pool difficulty,
infrequent shares limit the effect on sustained mining rate.

The regression tests reopen copies of a live 32-slot checkpoint after
a hit, a pending intent, an ACK and the final miss. They check the exact
consumed prefix, the uncertain count, replay rejection and coverage of
the next reservation. A mixed group also checks ungrouped writes, a
clean disconnect, out-of-order completions and an interrupted send.

## Reading back only the winning tile

The production miner asks for the first winning index and downloads
one 32-bit word per milestone from that tile using a pitched CUDA copy.
Thus a compact hit returns 128 transcript bytes instead of 7,864,320,
and a wide hit replaces an 8,388,608-byte read with the same 128 bytes.
A miss still returns no transcript. No extra device storage is needed.
Callers of `compute_cuda` keep dense downloads unless they explicitly
request `TranscriptDownload::winner` with a device jackpot scan.

The result carries a separate fixed-size array, shape and absolute
anchor. The coordinator accepts the tagged form only from a deferred
hit. The proof code checks that the anchor, grid and device flags agree
and rejects mixed buffers. The scalar CPU oracle independently compares
every word. The earlier full GPU replay of each batch winner, range
checks, independent root comparisons, Rust proof builder, structural
preflight and Rust verification all remain in the path. For a zero row
a 4096-byte comparison now proves the int7 range condition. Every other
row is checked byte by byte. The independent digest still covers all
signal bytes. No row is trusted based on a recorded mutation list.

### Regression checks

* Run `neuro_attempt_cuda_bench --compact-reload` on an exclusively
  reserved RTX 5080 Laptop GPU. All ten reload cases selected a nonzero
  offset. Both dense and tagged CUDA hits agreed with the CPU search
  over the full transcript. Each 32-word set matched, all ten hard
  bounds missed, and dense and packed multiplication agreed on all
  19,660,800 words.
* The host tests reject a changed anchor or shape, invalid hit flags,
  mixed or truncated buffers and a pair of transcript errors that
  cancel in the folded message. The valid selected transcript yields
  the same proof bytes as the full CPU fixture. Boundary tests exercise
  -128, -65, -64, 64, 65 and 127 at four positions with an empty
  mutation list. The valid-range modifications fail commitment checks.
* The suspension code is now a dependency of the CUDA and host libraries.
  This fixes unresolved lease symbols in the standalone CUDA host test.
  The build passed 25 Linux CPU and 15 Windows CTest cases and 107
  Python checks.
* Follow the [rollover and recovery procedure](compact-occupancy.md).
  The pinned upstream checker accepted 66 compact and 66 wide proofs
  across seed rollover, plus two proofs from each of the two context
  reclaim tests. This is separate from the timing series below.

### Time to deliver 66 solutions

Use a fresh loopback working directory per run. Run the same
`tools/test_miner_loopback.py` with `--backend cuda --device 0 --compact
--batch --rollover --rows 1536 --cols 5120` and the executable under test.
Use the 66 `receipt_ms` observations measured from job notification.
Subtract consecutive timestamps for the 65 gaps. This deliberately
forces a hit on every attempt. It measures the delivery path including
the network thread, local receiver, GPU replay, host validation and
journal. There is no public credit. Use one exclusive GPU lease, a
process-tree timeout and the normal power settings.

The intermediate binary used the new ledger and winner downloads with
the old byte-by-byte range test. To reproduce it, restore the previous
`std::all_of` range check from test.14 inside `validate_signals` without
changing the winning transcript code. SHA-256 values for the tested
Windows executables follow.

* Test.14 `d0f61034f4a48d7cb19aa80cc103fe17d743514b3c36bb33b64a25ebc73c1e29`
* Intermediate `03e5f84e85d02e424cde132ce8c18afd56f850551805a75138ace963728a42ef`
* Test.15 `6cf8e0da69ebe3b3bef4c7e884a7f16e8f727857c1bbdeaa8abe87921b218bd7`

| Order | Build | First ms | Last ms | Mean gap ms | Longest gap ms |
|---:|---|---:|---:|---:|---:|
| 1 | 14 | 188.482 | 1221.811 | 15.897 | 68.298 |
| 2 | Intermediate | 254.138 | 1044.129 | 12.154 | 67.472 |
| 3 | 15 | 304.918 | 1061.286 | 11.636 | 67.153 |
| 4 | 15 | 251.498 | 1007.435 | 11.63 | 65.116 |
| 5 | Intermediate | 246.699 | 1130.136 | 13.591 | 68.702 |
| 6 | 14 | 243.253 | 1278.091 | 15.921 | 70.428 |
| 7 | Intermediate | 255.309 | 1091.821 | 12.869 | 68.065 |
| 8 | 15 | 252.089 | 1023.165 | 11.863 | 67.92 |
| 9 | 14 | 253.237 | 1322.171 | 16.445 | 69.432 |
| 10 | 14 | 240.398 | 1302.354 | 16.338 | 67.847 |
| 11 | 15 | 241.437 | 989.228 | 11.504 | 65.622 |
| 12 | Intermediate | 253.031 | 1082.284 | 12.758 | 67.729 |

Average time to the last receipt fell from 1,281.1 to 1,087.1 and
then 1,020.3 ms. Test.15 took 20.4% less time than test.14 on this
workload. Average first receipt latency **increased** from 231.3 to
262.5 ms. The longest gaps were still around 66–70 ms. This comparison
does not measure a 20.4% improvement in sustained Pearl mining.

## Test.15 paired Pearl comparison

Use the [same-target procedure](compact-checkpoint.md) on the same
RTX 5080 Laptop GPU. Run one bounded worker at a time under the exclusive
lease with fresh local profiles and journals. Use the same synthetic v3
job, target 2^210, SRBMiner-MULTI 3.9.2 at intensity 31 with CPU disabled,
and the test.15 executable above with `--compact --batch`. Set 110 seconds
per capture and discard 20 seconds from each for the steady comparison.
Keep all 110 seconds for the separate startup-sensitive counts. Retain
the laptop's clock and power policy.

| Order | Worker | First s | All verified | Last 90 s | GPU % | SM MHz | W |
|---:|---|---:|---:|---:|---:|---:|---:|
| 1 | SRBMiner | 9.266 | 138 | 122 | 90.64 | 1604 | 84.69 |
| 2 | Test.15 | 3.161 | 116 | 91 | 91.42 | 1556 | 90.30 |
| 3 | Test.15 | 0.382 | 114 | 92 | 90.22 | 1582 | 95.22 |
| 4 | SRBMiner | 9.169 | 145 | 128 | 87.04 | 1647 | 89.70 |

All 513 [receipts](verified-share-cost-receipts.json) passed the pinned
official checker and were distinct by both roots and selected rows.
NEURO delivered 230 versus 283 solutions over 220 seconds per program.
The steady intervals yielded 183 versus 250 over 180 seconds per program,
or 1.017 versus 1.389 verified solutions per second. The observed deficit
was 26.8%. This does not establish a change in relative speed from the
test.12 counts of 195 and 294. Both counts decreased and individual
solution arrivals are noisy. SRBMiner led in both paired comparisons.

## Kryptex EU

The installed Windows package `v0.4.0-test.15-616f375` passed the 27-file
manifest check. Run `start-compact.bat` on a dedicated GPU with a private
local profile and `NEURO_MAX_SECONDS=118`.

| Trial | Jobs | Attempts | Tiles | Found | Sent | Accepted | Rejected | Stale | Lost | Timer TH/s |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 8 | 278171 | 17090826240 | 2 | 2 | 2 | 0 | 0 | 0 | 75.937 |

The launcher ran for 120.759 seconds (74.202 trillion MACs/s including
startup and exit). Both submissions were acknowledged. That confirms
the live path on this release. The sample is too short to estimate
income or relative pool performance. The process exited cleanly and the
previous stopped state of SRBMiner was restored.
