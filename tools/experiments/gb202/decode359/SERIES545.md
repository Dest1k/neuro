# TP4 r43/1214 series protocol and service recovery

25 December 2026. Recorded before the series. The cold PAIR506 screen remains
a failure. It does not isolate a cause.

## Service recovery

The original resident exited before recording a return intent. After the
operator received authority to finish recovery, a fresh independent service
verified the unchanged C model, original image and the exact temporary
activation. Ten earlier terminal requests on that activation lacked proof
of delivery. They remain unconfirmed. No request was replayed.

R532 withdrew before exchange. A drain snapshot had aged during checks.
Its early responder exit also exposed a short failure of the maintenance
response. The affected path now rechecks the same closed admission state
after the slow checks, verifies an unchanged owner and keeps the responder
through cleanup. An open-service thermal check separately stopped at the
90 °C GPU limit. A bounded stock hold C538 lowered readings from
89/89/85/84 to 54/53/49/49 °C and returned control to the stock manager.

After the independent P542 proof, R543 drained prior work, returned the
stock gateway and confirmed opening in 11.726 seconds. The stock activation
had four admissions and four completions at confirmation, with zero active,
pending or unknown. Access denial without authorization, health and model
listing returned 401, 200 and 200 respectively. A second check confirmed the
same serving model, registry, protections and management. The temporary
image and previous stopped observer were archived. The next stopped observer
uses the same eight source artifacts. In P546 the real independent resident
saw issuer exit before any release, with no model request or access change.
The expected missing release was recorded at the controller.

## Isolated OBS cost

[OBSCOST524](obscost524-measured.json) measured synthetic events on a local
CPU. The synchronous logger serializes, checksums and sends a datagram.
Median warm record cost was 27.05 µs over 100 observations, versus 73.25 µs
for a first record over ten independent starts. A reader call took 37.7 µs
at the median. Reader time is separate from the writer. A synthetic backlog
of 17 exceeded the default batch of 16. No production backlog or causal
attribution follows from that test. The observer remains unchanged.

## Frozen comparison

Use one cold start of OBS followed by one cold start of stock C. Each arm
has a first request, one warmup, then 20 measured positions. Use the same
371-token input, generation parameters and 192-token output target. All
44 requests have separate, single-use identities and delivery receipts.
No miner, agent work or other client traffic is allowed in the measurement
interval. The 1.35 s minimum settling gap is outside the request timer.
Require actual cached-token counts from usage, paired by position. Report
first and warmup separately and show every cache miss. An unmatched cache
state, missing coverage, unverified delivery, extra request or partial
series prevents acceptance. No outlier removal or replay.

Apply ORDER535 at 2cbbc09e08117ca8a6fd2bc5e49f495245fc8768. Report
per-arm median, nearest-rank P95, range, individual extrema and paired
ratios. Record admission from client start to body sent, first useful text
and completion from body sent, as well as both client-inclusive totals,
visible inter-group gap P95 and maximum. Measure full throughput and the
ORDER535 rate proxy of 192 divided by time from first text to completion.
Separately report delivered tokens after the first group divided by time
to the last group using actual usage. Group gaps cannot identify token ITL.
Keep admission cost separate in the report. Timing ratios above 1.05 or
throughput ratios below 0.97 on paired medians fail the corresponding
screen. Retain all errors and all failures.

Within the 20 warmed stock observations compare ten consecutive pairs,
second over first, and separately compare positions 11–20 over 1–10.
Apply the same bounds. These are diagnostics with ten pairs each. They
are not another 20 independent stock pairs. A noisy stock control blocks
attribution to OBS. A failed screen triggers investigation of cache, order,
warmup, client and transport and a targeted repeat. Fixed order cannot
separate a load-order effect. A clean screen allows one controlled joint
experiment with immediate yield and the existing apparatus protections.

## L547 and R552

The first series attempt reached the temporary gateway on TP4. Before
changing the model, telemetry showed 5,555 MiB free on each card. This
snapshot does not describe the minimum under a long request. Model admission
closed and drained but the controller exited 1.34 s after the holding
checkpoint. There was no hold intent, model switch or control request.
The worker independently reopened the unchanged C instance. The gateway
return then rejected the absence of a new C acceptance and promotion.
Neither receipt can exist when no new C is launched.

No earlier live command was repeated. After checking that all earlier
operators had exited, an independent recovery verified the unchanged C
process, its model and gateway receipts, inactive control paths and hardware
limits. It allowed two active requests to drain and restored the stock
gateway in 22.515 s. All eight admissions at final verification completed,
with no unknown outcome. The inactive gateway image was archived.

The new pre-HOLD branch checks the complete unchanged-model ledger, gateway
revisions and authority separately from a model promotion. Replay against
the L547 records matched the preserved owner and revision 4. Twelve isolated
tests covered normal and rejected return paths. The original controller
did not preserve the precise exception. A changing socket inventory
reproduced the same failure before HOLD with both 2 and 44 positions.
The revised path resamples only named transient transport states under a
250 ms bound. It never repeats a command. Controller error location is
recorded outside the state machines without inputs or request content.
The stopped observer, workload, comparison criteria and protocol are
unchanged. P553 confirmed issuer exit before release. L547 contributes
zero measurements to the comparison.
