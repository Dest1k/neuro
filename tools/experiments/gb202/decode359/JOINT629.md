# L629 · Exploratory TP4 decode trial

25 December 2026. A separate owner decision authorizes limited research
while the OBS/C and C/C controls continue. [SERIES545](SERIES545.md) stands
as published. Its failed screens are retained.

## What was locked before launch

Use the same synthetic 371-token input and 192 output tokens. After the
first request and warmup require 256 actual cached tokens. Shut down the
stock miners and verify isolation on all four cards. Keep the existing
memory, thermal, service and recovery limits. Do not send a request again
if its delivery is uncertain.

- Calibrate one isolated compact workload on four ranks without a model
  request. Observe initialization, readiness, drain and device release.
  Any failed rank stops the dependent experiment.
- On the same OBS load measure position 2 with the Kraken workers held.
  At position 3 permit one attempt per device at 1 per mille, only after
  visible output progress and live decode evidence. The gateway must still
  identify the same request. New demand, pressure, lost evidence or a
  closing stream withdraws the permission. Complete accepted replies.
- Keep the original 5% cost and 97% rate screens against the control.
  Guard publication with 105% of the earlier warmed OBS maxima.
  These were 1,082.842 ms from send to first content, 23.737 ms for the
  longest visible group gap and 1,406.522 ms from send to finish.
  Preserve the measured admission interval separately. Grouped SSE progress
  cannot establish individual token latency.
- Report the common revocation edge to each drain acknowledgement (5 ms)
  and device reset to confirmed release (300 ms) separately. Retain the
  time to enter each rank's pipe, including serial dispatch. A rank may
  finish its only attempt before the common revocation decision.
- Distinguish a completed attempt during the observed decode interval from
  overlapping GPU kernel intervals. The latter requires synchronized
  device traces. Count verified tiles once, give separate rates over
  decode and elapsed time, and retain unknowns when evidence is missing.
  A pacing input of 1 per mille does not specify measured utilization.
  The compact fixture is local. It does not submit work to a pool or
  estimate sustained mining yield.

The research pair is excluded from observer qualification. The original
return path remains provisioned even if the trial produces no data.
A single sequential pair can reveal a problem but cannot attribute a
performance change to either system.

## Execution evidence

The new passive feed mirrors validated OBS packets for use during the
reply. A live gateway signal tracks demand before the cold attempt and
during the selected requests. Neither feed is required to finish a
previously accepted reply.

P628 observed the issuing process disappear before access changed.
The independent guardian completed the exercise. There were no active
or pending requests at that check. One historical delivery with unknown
outcome remained in the original activation's cumulative count. The
first drain preserves that count and must reject any new loss.

L629 then entered maintenance, drained accepted requests, held the stock
miner and stopped C. The observer container ran with C stopped and four
vLLM worker processes appeared on the GPUs. This is a startup observation.
No hash rate or paired measurement is inferred from it.

## Offline work

The bounded [yield calculation](ackrange631.py) includes the delay from
the common revoke decision to the acknowledgement on each rank. Counting
only the interval after the rank noticed HOLD would omit dispatch and
the wait for the worker to observe it. The tests cover that distinction,
early completion, missing work, absent receipts and an independent
device release deadline.

Inspection of the pinned executor found lazy CUDA setup after its CPU
preparation signal. The separate [allocation experiment](warm624.patch)
moves context, stream and compact buffer allocation under warm HOLD before
the preparation acknowledgement. It preserves the ticket check and
cancellation path and does no useful computation under HOLD.
A local CUDA build and CPU tests including re-trim and stop during
preparation succeeded. First copies, kernel loading and completion remain
to be measured. The L629 executable is unchanged.

## First hardware observations and stop before the pulse

Both replies passed the stream, content and delivery checks. Each
completed at 192 generated tokens in 32 visible groups. The trace was
closed and bound to this run. The two positions below are the initial
request and the warmup. There are **zero measured pairs**.

| Observation | First | Warmup |
| --- | ---: | ---: |
| Actual cached tokens | 0 | 256 |
| Client admission, ms | 1,333.642 | 1,238.222 |
| Send to first useful content, ms | 1,111.170 | 997.559 |
| Send to finish, ms | 1,512.538 | 1,320.761 |
| Client start to finish, ms | 2,846.179 | 2,558.982 |
| First to last visible content, ms | 331.378 | 318.760 |
| Tokens per second from send to finish | 126.94 | 145.37 |
| P95 visible group gap, ms | 25.496 | 15.580 |
| Maximum visible group gap, ms | 25.882 | 22.466 |
| Verified prefill callbacks | 1 | 1 |
| Verified decode callbacks | 32 | 32 |

The partial trace was checked against exactly the two completed requests,
their captured content, operation seal, clock bounds and terminal records.
Each request also produced one detail without a timestamp and one empty
event. Neither was counted as a timed decode step. Coverage held through
EOF on each stream.

The cold phase stopped while waiting for the first zero-duty trim
acknowledgement. Four child PIDs had been observed in their expected
process groups. All four output files were empty and there was just
one local work ledger. The first trim frame had been issued **before**
the worker handoff, executable startup, device enumeration and ledger
open. The ledger appeared about 356 ms after its profile was created.
This is a filesystem interval, not a measured command latency.

The failing check combined a 345 ms command age and a live protection
predicate. No independent failure label distinguishes them in this run.
The warm preparation and positive duty paths were never reached.
No paired control, concurrent hash rate, pool credit, measured
revocation latency or GPU kernel overlap is claimed.

The resident stopped OBS, and all four devices were clear before the
start of C. Temporary workers were gone. The next change separates the
worker startup interval from a fresh first HOLD while keeping the
command lifetime and the hardware sampling limit intact.

## Return and post-run checks

At 20:01 MSK on 25 December, the original resident reported the gateway
return and guardian completion. A real C response was accepted. An
independent check and the archive check agreed on the activation, the
return effect, the retired actors, restored stock management, four boards
and HTTP checks (401, 200, 200). The new gateway had completed six of
six admissions with no pending, active or unknown outcome at archive time.
The negative trial outcome is unchanged.

A later read of this same open activation found **one** unknown delivery.
The count remained one as admissions grew from 36 to 54 and completions
from 34 to 51. The difference also included one and then two in flight.
No unknown request was retried. The archive describes the return instant,
not a promise about later traffic.

## Preparation with C still loaded

The next long switch is deferred. After [WARM624](warm624.patch),
[READY643](ready643.patch) adds an opt-in handshake for the compact
one-attempt build. Wait for zero progress on each new process before
sending the first trim. A zero-duty acknowledgement allows preparation
only. A preparation record from every worker must then precede a fresh
zero-duty command and its acknowledgement. Only the resulting NPREP1
can enter the publication path. No previous command is extended.
The separate limits cover process start (3 s), preparation (8 s), command
freshness (350 ms), acknowledgement (345 ms), final preparation response
(330 ms), hardware sample coverage (250 ms), the one attempt (5 ms) and
resource release after reset (300 ms).

The GPU binary was built offline. SHA-256
`7d822e00283b2b7de06ec2ddccf26319aa2499052c3e841fe6f358d1aa153e9f`.
CPU injection delayed an early stage by 405 ms, preparation by another
405 ms and the new zero-duty command by 400 ms. The delayed attempt and
stop paths passed 58 and 40 assertions. Stop and trim during preparation
passed 23 and 29. The process fixture passed 24 tests and simulated board
supervision passed five. These tests do not measure CUDA duration.

Two closed archives yielded 22 and 2 verified reply traces. Replays use
the actual cumulative SSE samples and recorded first and last callback
times for each run. Intermediate callback times, demand and device events
are simulated. No missing token count is interpolated. The first replay
exposed a missing prefill check. With a contiguous sequence of decode
events and no prefill, the old path could send four positive commands.
The candidate binds the prefill to the same reply and requires it before
the first decode. Delivery is independent of permission to compute.

The planned three matched pairs use the same OBS activation with fresh
workers and new request identities. Target visible groups 3, 12 and 22,
respectively, retaining one attempt at 1 per mille. The same point is
observed without computation in each control. This tests early, middle and
late placement separately. An unsuccessful, unverified or degraded trial
cannot justify more load. Only a proven local skip with zero positive
writes, complete replies, healthy service and verified release is eligible
for the next independent pair. No position can be repeated.
