# r43/1214 on four GPUs · passive observer first

24 December 2026. The first hardware result must show DeepSeek answering on
four ranks, prefill and decode observations from the passive logger, and the
measured change in service quality compared with clean C. No such measurement
was made in LIVEC386. The operator found a recovery incompatibility before
restricting access. No hardware operation was issued. Once recovery and site
readiness are established, run the observer directly. Following a successful
screen, proceed to controlled simultaneous work under the [existing
program](README.md#order-and-controls). The independent studies below do not
gate that sequence.

## What must survive the switch

EARLY383 exercised the independent recovery process on an isolated local
service manager. It armed before the first change. Ten cases across four
revisions retained the existing service once and restored the saved instance
once per case in the other nine. The manager rejected 83 stale deliveries.
The last revision covered a silent controller stall with both locks held.
The full matrix was not repeated on that revision. Two earlier failures
remain recorded. The stop handler required a claim before one existed, and
an abnormal exit left a simulated object running without a stop callback.
All 602 files in the manifest and the saved verifier output were checked.
Docker, model load, GPU release and service recovery on the site were outside
this fixture.

LIVEC386 checked the actual saved service contract. Running C already has
an owner and uses its original stop handler. The trial's ticket requires
an unowned slot. An after-the-fact claim would misrepresent how C started.
Retain its original stop path. Bind the independent handler to the current
boot, owner, invocation, full container ID and saved specification before
restriction. If C stopped, require its matching termination record and actual
release. Bind subsequent jobs to their own exact instance. Reconcile any
uncertain stop or start before taking action. See the [recovery budget](SAMEBOOT367.md).

ADOPT389 matched the running C instance across two read-only observations
440 ms apart. The original owner and generation 57 were unchanged. The local
guardian preserved C before a stop and exercised recovery after a confirmed
stop in a simulated service environment. The running trial still needs a
release path of its own. A prior C stop receipt cannot establish that the
trial has exited. No live switch or recovery was performed in ADOPT389.

### Recovery after a trial has acquired the slot

The current release check requires the live slot to equal the stopped C
revision. It must still hold immediately after stopping C. Once a trial
takes the slot, the original stop receipt is historical evidence. Requiring
the slot to return to that revision would reject a legitimate trial stop.
Resetting its sequence would also invalidate protection against late starts.

Keep the original stop proof and the current slot separate. The independent
guardian can reuse the EARLY383 transition under the existing exclusive
dispatch barrier and slot lock. Seal the active generation once against the
current revision before resolving trial ownership. Reconcile any in-flight
job and bind its address and invocation to this operation.

| Observed state | Evidence required before restoring roles |
| --- | --- |
| Pending, no owner | Resolve the exact queued or started unit. Confirm no launch can still take effect. |
| Owner assigned, no claim or effect | Retire the matching unused ticket and verify the stopped instance. |
| Claim consumed | Match the owner and actual job. Require a separate trial stop receipt and verified release. Reconcile an interrupted launch before any dispatch. |

In every case verify the instance, processes, jobs, container and GPU release.
Move the stopped trial out of the service role before moving C back, accounting
for a partially completed move. Bind the single return to the saved C identity
and the current revision. Do not rotate twice, synthesize a stop receipt, or
reissue an operation of unknown outcome. The existing independent readiness
check and full recovery reserve still apply. This is a source review and
integration design. Site recovery from a running trial remains unverified.

### RETURN395 · fully activated candidate

[return395.py](return395.py) adapts a copy of the archived guardian source.
It verifies the historical C stop command while its original generation
still applies. For an activated candidate the next three revisions must
correspond to the issued ticket, assigned owner and consumed claim. The
guardian seals that generation once, observes the stop of the exact trial,
and requires the coordinator, service manager, supervisor and release
observations to agree. Only after both roles are restored can the original
C start path consume the new revision. Loss of the stop reply after a real
state transition in the fixture leaves an unresolved outcome. The code
does not send another command.

[Seven CPU cases](test_return395.py) passed with an isolated copy of
ADOPT389 and simulated external I/O. Both the legacy and activated return
paths completed. The wrong candidate, missing termination record, retained
GPU context, failed role move and lost reply all prevented a C start.

Operator integration must supply the candidate pin independently from the
verified build, observe the exact released unit and four GPU contexts,
and restore the two stopped roles under the caller's slot lock. The adapter
must not take that lock again. Current isolation, delivery, reserve, final
readiness and reopening remain operator responsibilities. This branch
requires a settled activation. It does not resolve a pending or interrupted
start, a partial role exchange, or an in-flight command. Those states must
be handled before any site switch. No live operation was issued.

## Historical delivery gap

The previous reference had three unknown outcomes. RECONCILE379 recorded
four in the same gateway generation, with 2,231 admissions, 2,226 completions
and one active request. The engine had one running request and the private
path check was inconclusive. The archived sample cannot support a switch.

[bind390.py](bind390.py) adapts the unissued RECONCILE379 caller in memory.
Its two inputs are the patched job source and the pinned observation bytes.
The initial public read checks historical continuity only. It retains the old
floor and requires the exact 3 to 4 transition, matching process, revision
and monotonic counters. A new gap invalidates the transition. A separate
pair of fresh reads must bracket an idle engine, verified direct isolation
and clear delivery paths with unchanged traffic. Only the exact last
observation can supply a new reconciliation key to the strict barrier.
All four prior outcomes remain unknown. No delivery credit is inferred.

The witness import now runs inside the observation function because the
release directory is unavailable at initial staging. [Tests](test_bind390.py)
exercise the patched call in a temporary copy with simulated I/O, including
the check before intent, the single-use handoff and the first closed read.
A new unknown at any of those four sample boundaries is rejected. No issued
source, credential, service or ledger is changed. The operator must use the
new operation's own schedule and verified recovery reserve. Historical
lease durations from the replay have no bearing on the new window.

## Measuring the observer

Freeze the existing [quality screen](quality359.py) on clean C before the
observer comparison. Use the same synthetic inputs, client instrumentation,
scheduled release offsets, warm state, actual prefix hits, sampling settings
and TP4 layout. Keep miners off for both legs. Retain the reader's bound
event, measurement boundaries apart from warmup, phase counts, omitted
runs, sequence gaps, stale periods and delivery lag. Verify all four ranks
and sample free memory on each. A callback for DP engine zero does not
attribute GPU work to each rank.

[impact386.py](impact386.py) consumes the operator's two verified exit
records for each leg, ordered by planned slot. Supply verified run identity,
recipe signature and planned request IDs from the corresponding operation.
The reports alone cannot authenticate a mode, recipe or running plugin.

```python
from impact386 import capture, baseline

control = capture(c_exits, mode="C", **c_evidence)
compare = baseline(control)
observed = capture(observer_exits, mode="observer", **observer_evidence)
report = compare(observed)
```

Each evidence mapping supplies `order`, `run`, `signature` and `verified`.
Use distinct runs, disjoint IDs and the same verified signature. The
371/256/192 profile had 14 readable clean client records across seven
archived controls. They tested the adapter only. The new comparison needs
contemporaneous measurements. Report per-stream first useful text, total
time through client finish, p95 and worst visible group gap, group count,
delivered tokens per elapsed second and cohort throughput. Inspect actual
request spacing alongside the deltas. A timing increase over 5% or a rate
below 97% of control is outside the pilot limits. Any new error invalidates
the comparison. This yields neither individual token latency nor tail
acceptance, and never enables work.

CLOCKMAP384 identified an important constraint for later concurrent trials.
The client uses BOOTTIME and the passive reader uses MONOTONIC offsets.
Callback delivery cannot establish that the represented engine step
followed visible text. Keep these records separate until the source time
and clock relationship are established. This does not prevent passive
phase observation and independent client comparisons.

[ORIGINTIME388](ORIGINTIME388.md) reproduces a missing timestamp on
empty output. Report those callbacks separately in the passive comparison.

## Parallel CPU work

[CUTREAD387](cut387.hpp) checks the revoke flag before reading a telemetry
record and again before consuming it. Revocation observed during the read
excludes that record. A callback already past the second check can finish.
This property is insufficient for executor admission or an independent stop.
All 518 [scenarios](cut387_test.cpp) passed with UBSan and optimized GCC
15.2. Median optimized times across 31 batches of 65,536 were 0.323 ns
per empty call and 0.380 ns per record in a full batch. The benchmark
inlines synthetic callbacks on a single thread. It measures neither
cross-thread response nor GPU yield latency.

[DISCARD399](discard399.hpp) distinguishes a record fetched during
revocation from a consumed record. A failed fetch contributes neither.
An in-progress consumer may finish. The [CPU test](discard399_test.cpp)
passed 519 cases with UBSan and optimized GCC 15.2. In 31 alternating
batches of 131,072 calls or records, the empty-call medians were 0.291 ns
for CUTREAD387 and 0.323 ns with accounting. Full batches took 0.366 and
0.365 ns per record respectively. This single-thread inlined workload
shows no meaningful throughput gain. It says nothing about cross-thread
revocation or GPU yield. The live executor was unchanged.

### PUBLISH404 · publish the batch totals together

[Counter404](publish404.hpp) pairs the consumed and discarded counts in
one 64-bit release store. A reader uses one acquire load. Exactly one
writer updates both 32-bit totals. Before either total overflows, the
writer must close the accounting interval and retain outstanding counts.
A declined update leaves both totals unchanged. Reset only after all
readers have left. This option requires lock-free 64-bit atomics.

The [CPU comparison](publish404_test.cpp) checked the overflow boundaries,
the final pair and a fixed 1-to-2 ratio during competing reads. It passed
with UBSan and with `g++ -std=c++17 -pthread -O3`. Five optimized runs of
1,048,576 updates each gave median writer times of 0.421 ns per batch for
the packed store and 5.388 ns for a packed atomic add. These are local
loop averages for constant increments. Reader scheduling and overlap
were uncontrolled. The add is a synthetic reference without overflow
handling. This does not measure a gain in the executor, explain a GPU
latency difference or change the operating configuration.

### BATCHCOST408 · How often to publish counts

[The single-writer benchmark](batchcost408.cpp) compares local totals
with one checked Counter404 publication per batch, using the same two
revocation checks and the same synthetic integer sequence. Each pass
consumed 1,000,000 records. Both paths agreed on the sum, the number
of reads, the number consumed and the final counts in all 15 pairs.
Revocation before entry left the source untouched. Revocation inside
the third read gave two consumed records and one discarded record.

On December 24 both GCC 15.2 builds passed. Use
`g++ -std=c++17 -O2 -fsanitize=undefined -fno-sanitize-recover=all batchcost408.cpp`
for checking and `g++ -std=c++17 -O3 batchcost408.cpp` for timing. The
five optimized pairs alternated order. All values are ns per record.
Deltas are computed within pairs before taking the median.

| Batch | Local median | Publish median | Median delta | Range of paired deltas |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 1.0823 | 1.2657 | +0.1834 | +0.0210 to +0.4062 |
| 8 | 1.1322 | 1.0779 | −0.0428 | −0.1075 to −0.0006 |
| 64 | 1.0744 | 1.0501 | −0.0243 | −0.1283 to +0.0959 |

Only the single-record case showed a consistent extra cost. These short
local loops have no competing reader. Code generation and scheduling can
affect both timings. Negative deltas do not establish an executor speedup.
The trial gives no reason to delay a revoke check, change the live batch
size or attribute the hardware throughput difference to accounting.

### CACHELINE457 · Concurrent counter publication

[Source](cacheline457.cpp) and [optimized loop timings](cacheline457.csv).
On December 25 the local x86-64 CPU reported a 64-byte L1 data line.
Four 16-byte Counter404 objects share one aligned span in the dense case.
Each occupies its own 64-byte slot in the other layout. Each writer owns
one counter and publishes (1, 2) 1,048,576 times after the common start.
All 576 counter snapshots, including inactive zeros, matched across 24
UBSan and 120 optimized cases.

Build with GCC 15.2 and `-std=c++17 -pthread`. One checking run used
`-O2 -fsanitize=undefined -fno-sanitize-recover=all`. Five `-O3` runs
each produced six alternating pairs per writer count. The loop span is
the latest finish minus the earliest start. The median paired ratio
divides dense by separate within each pair before taking the median.

| Writers | Median dense span | Median separate span | Median paired ratio | Shorter with separate slots |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 0.664 ms | 0.640 ms | 1.01 | 18/30 |
| 4 | 4.881 ms | 0.872 ms | 5.57 | 30/30 |

The four loops shared a positive wall-time intersection in both layouts
in 28 of 30 pairs. The median ratio for that subset was 5.59. Including
wake and join time gave 4.77 across all four-writer pairs. No processor
affinity or hardware counters were used. Wall-time intersection alone
cannot prove simultaneous execution on separate cores.

This supports spacing out independently updated counters if a shared
array is used. The production engine uses EngineStats with compute and
network threads. It has no such four-writer Counter404 array. The
experiment establishes no change in GPU throughput, pool credit or
inference performance.

### ENGINEPAIR459 · Compute and network counters in EngineStats

[Source](enginepair459.cpp) and [optimized runs](enginepair459.csv).
The stand includes the real EngineStats header. Each compute iteration
updates misses, tiles and attempts with relaxed addition. The network
loop updates submits, accepted and jobs with sequential consistency.
Those three events occur separately in the actual engine. The stand uses
one synthetic batch of three updates per iteration, with no network I/O.

GCC 15.2 on x86-64 reported 8-byte type alignment for EngineStats.
The stand aligned the instance to 64 bytes. Compute field offsets were
16, 88 and 8 bytes, with network fields at 80, 32 and 104 bytes. The two
writers therefore shared both 64-byte lines. The control put compute
fields at 0, 8 and 16 bytes and network fields at 64, 72 and 80 bytes.
It also compacted each group. This comparison cannot isolate the effect
of sharing a line from that of the different field spacing.

From the repository root, build with
`g++ -std=c++17 -pthread -Inative/include -O3 tools/experiments/gb202/decode359/enginepair459.cpp`.
For checking use `-O2 -fsanitize=undefined -fno-sanitize-recover=all`
instead of `-O3`. One checking run and five optimized runs verified
all 1,296 counter totals in 216 cases. The metadata field
`misses_per_rare_packet` now specifies the denominator unambiguously.
Another 36 cases checked this label and identical counts. They are
excluded from the timing comparison.

Each optimized run alternated layout order across six pairs. The table
uses the compute loop alone for 1,048,576 synthetic misses. Ratios divide
EngineStats time by control time within each pair before taking the median.

| Network batches | Engine median | Control median | Median paired ratio | Control faster |
| ---: | ---: | ---: | ---: | ---: |
| 0 | 13.542 ms | 13.547 ms | 0.990 | 12/30 |
| 1,024 | 13.562 ms | 13.432 ms | 1.008 | 20/30 |
| 1,048,576 | 97.218 ms | 13.290 ms | 7.264 | 30/30 |

The 1,024 batches ran in a burst. Both layouts had overlapping loop
intervals in only 22 of 30 pairs. The median paired ratio for these
22 was 1.007. The median common interval across all 30 cases was 89 µs
for EngineStats and 16.3 µs for the control. Under equal counts the
loops overlapped in all pairs. Overlap in wall time does not establish
simultaneous CPU execution.

The stress case justifies testing a sustained competing writer where
one exists. Sparse writes show little gain on this host. Keep the engine
layout unchanged pending representative evidence. These timings do not
measure GPU throughput, pool credit or inference impact.
