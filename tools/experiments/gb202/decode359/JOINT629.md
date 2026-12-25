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
