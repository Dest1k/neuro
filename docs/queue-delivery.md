# Waking the network reader for a verified share

Test.18 retains the [test.17](compact-scan.md) CUDA worker, scan
geometry, journal, acknowledgment policy and inference controller.
The previous network loop could start a 50 ms receive just before
the compute thread queued a verified result. A new series cannot
retire the previous seed until the network thread has processed
the previous series' outstanding queue entries. A delay there can
stop useful computation. The receive timeout alone is not an upper
bound on total latency, which includes scheduling, encoding and
persisting intent.

## Change and scope

The producer signals when it adds the first item to an empty queue,
after releasing the queue mutex. The network thread remains the sole
socket and TLS owner. A wake is a hint to check the queue. The handles
live across reconnects and are destroyed after both threads exit.
On a read wait, a ready socket takes precedence over a local wake.
Buffered bytes survive an interruption. Neither handshakes nor writes
wait on the new signal. There is no polling frequency change.

On Linux the read wait polls a nonblocking, close-on-exec pipe alongside
the socket. On Windows the session attaches FD_READ and FD_CLOSE using
[WSAEventSelect](https://learn.microsoft.com/en-us/windows/win32/api/winsock2/nf-winsock2-wsaeventselect)
after the handshake. A second auto-reset event represents new work.
[WSAEnumNetworkEvents](https://learn.microsoft.com/en-us/windows/win32/api/winsock2/nf-winsock2-wsaenumnetworkevents)
clears the network event and retrieves the notification in one operation.

The producer never sends a share or bypasses a barrier. The network
thread still checks the connection and job generation, persists the
intent before the first byte, and settles each acknowledgment once.
The queue may already contain an old-job result when a replacement
arrives. A packet already in flight cannot be recalled.

## Paired timing source builds

Use separate disposable trees for each revision. Apply the same
[instrumentation](queue-timing.patch) to each one. The patch adds a
timestamp to a queued item and measures the time up to the call to
send the share. It emits the sample after the write. A separate counter
times waits at a 64-attempt rollover only if the queue was nonempty on
entry. It excludes time before taking the mutex. No timed code or
diagnostic logging is linked into the release.

Build both instrumented workers with the normal x64 Windows Release
configuration. Use the Python tools at f0de060 for both programs. SHA-256
of the timed executables follows.

* Test.17 `6faac7ccd57c4f396587e48a00c10d10fb38e59b55900a502931791a5b4b8646`
* Test.18 `585832f5c9229e84e30cb85896314caa7c70a47456f85164760edf7c92b79fed`

Use fresh folders on a dedicated RTX 5080 Laptop GPU with the normal
clock and power policy, one worker under an exclusive lease at a time,
and a bounded process supervisor. Run test.17, test.18, test.18, test.17.
The [capture peer](../tools/capture_panel_receipts.py) uses the same
synthetic v3 job and target 2^210 each time. Copy the capture folders
to the offline checker host. The generated measurement report and
local acknowledgments do not verify proofs. Run the independent check
for each folder.

```sh
git apply "$TOOLS/docs/queue-timing.patch"
# Build the worker in this tree before the timing command.
python -IB "$TOOLS/tools/bench_queue_delivery.py" --miner "$EXE" --sha256 "$SHA" --seconds 42 --folder "$FRESH"
python3 -IB "$TOOLS/tools/verify_panel_receipts.py" --verify-dir "$COPY" --compact --reference "$CHECKER"
```

[Measured samples](queue-delivery.json) contain the CPU time of the
worker process, elapsed process time, submission timing and receipt
timestamps. Each worker used a 45 s timer including an allowance for
drain. The peer captured proofs for 42 s from the job notification.
It continued acknowledging later submissions through clean exit.
All queue statistics include these late sends. Times are milliseconds
from enqueue to start of socket write, including the journal write.
The p95 is the nearest-rank percentile. CPU, wall and blocked columns
are seconds. Counted throughput divides by 45 s per process.

| Test | Verified in 42 s | All sent | Mean | Median | p95 | Max | Waits | Blocked | CPU | Wall | Attempts | TMAC/s |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 17 | 39 | 42 | 35.896 | 39.886 | 61.692 | 63.980 | 36 | 1.1148 | 4.4688 | 47.625 | 105184 | 75.294 |
| 18 | 42 | 47 | 2.364 | 2.325 | 2.959 | 4.016 | 0 | 0 | 4.1875 | 47.734 | 106368 | 76.141 |
| 18 | 42 | 43 | 2.576 | 2.434 | 3.295 | 7.663 | 0 | 0 | 5.1562 | 47.828 | 105856 | 75.775 |
| 17 | 50 | 54 | 30.908 | 30.560 | 58.437 | 63.717 | 41 | 1.1100 | 5.6719 | 47.656 | 103168 | 73.851 |

Across 96 and 90 sends, mean delay fell from 33.090 to 2.466 ms
(−92.5%) and p95 from 60.766 to 3.225 ms. Restricting to the timed
receipts gives means of 34.470 and 2.468 ms. Barrier waits fell from
77 totaling 2.225 s to zero observed. CPU time was 10.141 versus
9.344 s. The observed +1.86% in counted work (208,352 to 212,224
attempts) held in both adjacent pairs. Different hit counts, startup
and clock variation limit attribution.

All 173 captured proofs passed the pinned upstream checker. Both matrix
roots and both row selections together were distinct across the runs.
The actual counts favored the previous build 89 to 84. Each sample is
short and random. No claim of an increase in effective share rate follows
from this test. The timer gain cannot be added to the earlier
[SRBMiner comparison](verified-share-cost.md).

## Validation without timing instrumentation

The production code is `f0de060811605492509cb0e8b36be7bee28b72ea`. All 28 files matched the SHA-256 manifest before and after the tests.
The installed Windows package `v0.4.0-test.18-f0de060` contains the executable with
SHA-256 `deeb13ac8e75baadb698e7679a40e055c3ce8fbba318b162449b497ce42da794`.
The delivery timing patch is solely for a separate source build.
It is absent from both the runtime and the packaged tools.

The source and arithmetic fixture checks, 25 Linux and 15 Windows
CTest cases and 122 selected Python tests passed. On Linux the plain
socket and engine tests also passed with OpenSSL disabled. Tests
cover signals before and during a blocking read, partial frames, a
buffered complete frame, a pending signal during a TLS write, lost
ACKs and the first verified hit arriving inside a blocking receive.
The CPU replay tools passed 19 protocol and 15 recovery scenarios with
45 submitted proofs checked independently. Those replays cover the
separate replay client. The transport tests and worker trials above
exercise the changed code.

The pinned checker verified all 66 rollover proofs at 1536 × 5120 and
all 66 at 1024 × 8192. Forced context reclaim at 1024² and 1024 × 8192
produced two independently verified proofs per shape. These checks use
the same [rollover procedure](compact-occupancy.md) as the prior build.

### Replacing a job before the third acknowledgment

Run the packaged [turnover check](compact-scan.md#changing-a-job-with-submissions-outstanding)
three times with fresh directories. In each trial the peer sent four
replacements and the miner saw five jobs.

| Trial | Attempts | Tiles | Found | Sent | Local ACK | Local discard | Verified |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 21676 | 1331773440 | 12 | 12 | 12 | 0 | 12 |
| 2 | 20940 | 1286553600 | 12 | 12 | 12 | 0 | 12 |
| 3 | 21740 | 1335705600 | 12 | 12 | 12 | 0 | 12 |

All three traces contained exactly three submissions per productive
job. No further packet for the previous job arrived after any replacement.
In both prior test.17 traces the server saw a fourth packet for each
productive job. The transport still cannot promise zero late packets on
real networks.

### Limits

This test.18 turnover case sends the replacement **before** the ACK.
A further scripted regression held three verified submissions in the
queue and made an ACK and a replacement immediately available in that
order on the first write. Test.18 sent an additional old-job result
before reading the ready replacement. That regression is tracked
separately. The timing runs above used a single job per process.

### Kryptex EU on test.18

Use the packaged `start-compact.bat` under the same Windows account
with an existing private local profile and `NEURO_MAX_SECONDS=118`.

| Trial | Jobs | Attempts | Tiles | Found | Sent | Accepted | Rejected | Stale | Unknown | Timer TMAC/s |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 2 | 284608 | 17486315520 | 0 | 0 | 0 | 0 | 0 | 0 | 77.694 |
| 2 | 8 | 281984 | 17325096960 | 0 | 0 | 0 | 0 | 0 | 0 | 76.977 |

These two runs completed cleanly and restored the previous stopped
state. Elapsed process time totaled 239.740 s. They confirm receipt
of work over TLS. No qualifying share was found, leaving public pool
acceptance on this specific binary unverified.

## SRBMiner and test.18 on the same laptop

Use the [paired comparison procedure](verified-share-cost.md#test15-paired-pearl-comparison)
with fresh temporary profiles on the same RTX 5080 Laptop GPU. Run one
bounded process tree at a time under the owner GPU lease. Use the same
synthetic v3 job and target 2^210. SRBMiner-MULTI 3.9.2 used intensity
31 with CPU disabled. The packaged test.18 worker used `--compact --batch`.
Keep each in the order shown for 110 s from job notification and exclude
the first 20 s of each for the steady comparison. The full interval
includes startup after notification. Host clocks, display and power
policy stayed unchanged.

Use [capture and offline verification](verified-receipts.md)
with `--seconds 110` for both programs, adding `--compact --batch`
only on NEURO capture and `--compact` only on NEURO verification.
For telemetry, start a process-local 500 ms sampling thread before
launch. Measure time from the first notification write using the
peer's performance clock. For samples in [20, 110) average the GPU
utilization, memory activity, SM and memory clocks, power and temperature
from NVML device zero. Timestamps, executable hashes and reported means
are in the [paired receipts](queue-comparison.json).

| Worker | First s | All verified | Last 90 s | GPU % | SM MHz | W | °C | Samples |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| SRBMiner | 8.398 | 140 | 131 | 85.06 | 1637.77 | 89.71 | 78.38 | 178 |
| Test.18 | 4.431 | 114 | 95 | 91.84 | 1598.24 | 95.48 | 77.80 | 178 |
| Test.18 | 0.638 | 128 | 104 | 90.93 | 1615.04 | 99.38 | 79.74 | 178 |
| SRBMiner | 10.488 | 158 | 142 | 84.65 | 1602.74 | 91.47 | 79.32 | 179 |

The independent checker accepted all 540 distinct solutions at the
same target. NEURO delivered 242 and SRBMiner 298 over 220 seconds
per worker. Across the two 90 s steady intervals for each worker,
the counts were 199 and 273 (1.106 versus 1.517 verified solutions/s).
The observed deficit was 27.1%. This is a local same-target
comparison with random solution arrivals. Pool credits and internal
MAC counters are separate measurements. The difference from the earlier
test.15 comparison cannot isolate an effect of the network change.

### Receipt timing by commitment

A second offline check confirmed all 540 distinct proofs, the capture
hashes and the recorded receipt times. To reproduce, group each 110 s
capture by the A root returned as `key[0][0]` from `_solution` in
`tools/verify_panel_receipts.py`. Preserve the original order. Each
group here was contiguous. Measure the gap between each pair of
consecutive receipts in a capture and split the gaps by whether the
two A roots match.

| Worker | A roots | Roots with 1 / 2 / 3 / 4 solutions | Same-root median gap ms | Different-root median gap ms |
|---|---:|---|---:|---:|
| SRBMiner first | 83 | 43 / 25 / 13 / 2 | 100.1 | 796.0 |
| Test.18 first | 114 | 114 / 0 / 0 / 0 | — | 593.8 |
| Test.18 second | 128 | 128 / 0 / 0 / 0 | — | 659.4 |
| SRBMiner second | 89 | 43 / 26 / 17 / 3 | 119.0 | 776.85 |

Of SRBMiner's 298 verified solutions, 126 shared an A root with the
preceding solution. Counting only the first receipt per root would
discard these valid results. Each test.18 solution had its own A root.
Panels with no hits leave no receipt, so the gaps alone cannot establish
a compute rate. The steady comparison above counts every distinct
verified solution in the same time window.

## Compact CUDA experiments outside the release

The [earlier wide fused test](batch-scan.md) lost throughput.
The compact worker now uses a different packed multiply and occupancy
setting. Repeat the [physical transcript screen](compact-scan.md#physical-transcript-order)
with the same LCG inputs, launch order, 16 warmup orders and four
intervals of 32 orders with 192 operations per visit. Include the
packed multiply, fold and winner selection only. Retain the separate
control with the standard 256-thread jackpot scan.

For the register variant shift a 16-word register queue once per
milestone. Append the oldest word rotated left by 13 bits, XORed with
the current milestone word. For shared memory put the same state at
`(milestone % 16) * 128 + threadIdx.x` with a zero initial value.
Each thread computes its own final digest and reduces winning logical
indices with atomic minimum. Do not write an external transcript during
timing. For each fused variant compare all 983,040 folded words to a
CPU fold of the dense GPU control. Check 192 winner selections at bound
byte 1 equal to 4, including four misses, then set the bound to zero.
Both screens passed these comparisons.

| First screen | Registers | Resident blocks/SM | Local bytes/thread | TMAC/s |
|---|---:|---:|---:|---:|
| Separate | 166 for multiply | 3 | 0 for multiply | 86.855 |
| Fused, registers, three-block bound | 168 | 3 | 144 | 70.818 |
| Fused, registers, two-block bound | 195 | 2 | 64 | 85.394 |
| Fused, shared state | 178 | 2 | 64 | 83.133 |

In the second screen use literal word indices from the existing round
schedule for the keyed digest. For the separate alternative, directly
combine transcript planes q and q+16 for q in 0…15. Also compare all
1,966,080 words to the dense transcript for both separate variants.

| Second screen | TMAC/s |
|---|---:|
| Separate control | 85.747 |
| Separate with fixed indices | 87.043 |
| Fused, registers with fixed indices | 84.657 |
| Fused, shared state with fixed indices | 82.350 |

The separate fixed-index alternative gained 1.51% in this screen.
A final independent experiment included the combined scan and the
following panel's preparation. Use the [test.16 combined procedure](compact-indices.md#interleaving-the-scan-and-the-next-preparation),
128 threads per block, groups of 32 and a 4 KiB upload per attempt.
Keep the first preparation and last scan of each group unchanged.
For the combined launches, vary fixed indices for the scan digest and
for the uniform and permutation digests separately. The fixed scan
also uses the two-plane fold described above. All 192 winner selections
including 35 misses and the final 1,966,080 words matched. A separate
CPU scan confirmed the last winning index.

| Fixed indices | Interval 1 | Interval 2 | Interval 3 | Interval 4 | Pooled TMAC/s |
|---|---:|---:|---:|---:|---:|
| Neither | 82.830 | 85.661 | 85.436 | 84.035 | 84.475 |
| Scan | 83.981 | 86.967 | 86.658 | 85.283 | 85.706 |
| Preparation | 80.939 | 84.111 | 83.832 | 82.488 | 82.823 |
| Both | 84.030 | 86.873 | 86.942 | 85.538 | 85.829 |

Fixing scan indices alone improved throughput 1.46% across the four
intervals. Both improved 1.60%, but required 80 registers per thread
and allowed six resident blocks per SM, against 64 registers and eight
blocks with only the scan changed. These device trials omit proof
delivery and journal costs. None of the alternatives is in test.18.
