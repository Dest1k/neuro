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

## L554 and L557

L554 confirmed automatic independent gateway recovery in the unchanged-model
case. The series did not start. At the final pre-HOLD status check the
controller rejected the miner state. No HOLD was issued. The independent
resident recorded the reverse exchange and reopening. The original process,
stock gateway and access checks were verified again, with all six admissions
completed and zero unknown. A failed trial and a successful recovery are
separate outcomes.

Two subsequent reads showed a paused coordinator label with a busy backend
and no current pause proof. The label can persist while the backend checks
pause status again. An isolated run of the pinned code with that exact
combination reproduced the refusal at the recorded line. The precise
instantaneous state at refusal was not retained. The transport hypothesis
from L547 is insufficient to explain L554. This combination now permits
only a single request to stop the managed workload. It cannot certify
release of resources. Success still requires the explicit response,
inactive workload, stopped coordinator state, absence of residual mining
contexts, consistent generation and all four board protections. Ten
isolated tests of that change passed.

P556 proved issuer loss before release. L557 stopped at the open registry
check before any notification, gateway or model switch, or test request.
The predicate combines a freshness bound with an empty registry. Its
specific failing term was not logged. The untouched stock service was
verified with 38 of 38 requests complete, and an active request was seen
during a later check. Only the unused staged file was archived.
Neither run produced a comparison sample.

## L561, L564 and the retained C instance

L561 failed during the ownership check before allocation. The captured
exception had no inner location. Stock C and its original gateway remained
open. L564 retained the inner stack location in that failure path. The
first notice now lets requests finish on C before restricting direct routes,
with the same final drain and board checks. The miner transition accepts an
observed pause only for issuing an explicit HOLD when the resume margin is
sufficient. It still requires a stopped workload and independent checks.

L564 reached the drained and held states on four boards. The four accepted
requests had all completed, with zero unknown. A post-HOLD snapshot showed
6,700 MiB free on each card and temperatures of 66, 63, 57 and 59 °C. These
are single readings, not a headroom guarantee. The model gate closed once
but never reached the durable stopping state. There was no stop intent,
launch, or measurement request. The failure occurred after sealing the
original service and before the next gate update. An inconsistent TCP
snapshot in either of two checks reproduced that state locally. The first
exception was lost, so the cause on the server remains unresolved.

The automatic return rejected the sealed original service because it
expected a stopped model or the observer. After verifying the released
writer, original process, zero outstanding work, inactive observer and
unchanged protections, a separate one-shot recovery restored the same
service and restart policy, reopened access and released the mining hold.
The gateway resident exited without a return intent. The original C model
never restarted. The new recovery branch distinguishes the two-step gate
transition from a withdrawn stop and rejects an ambiguous command.

R569 and R571 withdrew before exchange. The first observed a transitioning
socket, the second observed a queue with outstanding data. Access reopened
with 31/31 and 60/60 completions respectively. Under closed admission the
new check allows up to 2.5 seconds for complete transport snapshots to
settle. It still requires a successful full snapshot and delivery check
before exchange. A persistent backlog or foreign owner fails the check.
Four isolated tests covered these cases.

P572 proved independent operation. R573 returned the stock gateway in
11.933 seconds. The open sample before the notice had 149 completions in
149 admissions. After return, access checks produced 401, 200 and 200.
The stock registry showed 4/4 completions and later 8/8 at archive, with
zero unknown. Neither L561 nor L564 supplied any OBS performance samples.

## Stage lineage and L577

The original model and its stopped observer remained intact after the
two-step gate recovery. P574 rejected the old creation key before allocation.
The stored recipe includes the gate sequence. Its creation sequence was
108 and the same model now held 110. The comparison with the creation
receipt now checks that exact retained-owner transition, the original
records and the independently confirmed return. Only the historical key
uses 108. Live observations must agree on 110. No receipt was rewritten.
P576 confirmed independent exit before release.

L577 recorded a nonempty TCP queue during the last isolation check before
HOLD. It issued no HOLD, model stop or generation request. The original C
service reopened. During gateway recovery the temporary maintenance
listener failed its readiness check after the route guard had been installed
but before any mapping or exchange. The exception did not retain a socket
error number. With the original workers gone and all four admissions
completed, a dedicated withdrawal verified the exact guard and notice,
removed them and verified service. P578 and R579 then returned the stock
gateway in 11.790 seconds. A separate read confirmed the original model,
unchanged protections, 401/200/200 and eight completions in eight admissions.
The old observer remains in the created state. No performance sample exists
for this attempt.

Pending bytes now require a fresh complete transport observation within
the existing 250 ms budget. A persistent queue still fails. The temporary
listener sets SO_REUSEADDR before binding. An isolated Linux test rejected
a second live listener on the same address. This change addresses a possible
rebind failure without establishing that TIME_WAIT caused the observed one.

## L581 and recovery before the first stop

The model worker reached the stop intent. Its transport snapshot still had
pending bytes during the pre-dispatch service check. The captured call
stack, sealed operation and unit records established that the stop command
had never been dispatched. No OBS start or measurement request followed.
This evidence was specific to this failure. A missing reply alone would
leave the operation unresolved.

H582 verified the same running C instance, restored its gate and restart
policy, and reopened the protected route. Following the independent P585
exercise, R586 restored the stock gateway in 11.484 seconds. The final
archive check found service ready, normal protections, 401/200/200 and all
eight admitted requests complete. No active, pending or unknown delivery
remained on that activation.

The model path now resamples a transient TCP queue within the existing
250 ms limit. Only a complete clean observation permits progress. A proven
local failure before dispatch records a withheld command. The unchanged
model return checks the exact intent, holder, generation and ledger and
rejects any dispatch, job or effect. Thirteen local model cases and 29
return cases passed. The P587 issuer-exit exercise completed before any
access change. The comparison protocol and observer remain unchanged.

## L588 before the gateway exchange

The first maintenance notice was published. The application registry drained
but the original transport still reported pending bytes during a snapshot.
The previous local loop allowed at most four observations separated by
25 ms, with a 250 ms ceiling. It could exhaust its attempts before the
drain deadline. The rejected snapshot does not identify a particular peer
or establish that a client's answer was lost.

The resident withdrew the notice before issuing a gateway command.
The same model and gateway remained active. An independent check confirmed
the withdrawal, open service, 401/200/200, 25 of 25 admissions completed
and zero unknown deliveries. During archival, service had already accepted
three more requests. Two had completed and one was active. The inactive
image was archived and the operation closed. No comparison request was
sent. This is a startup failure and has no inference performance value.

## Bounded drain and temperature check before L594

The first gateway drain now uses its single existing 30-second deadline
for full transport snapshots before covering the route, after coverage and
immediately before sealing. Each snapshot requires the same issuer, notice,
interval, counters and route protection. No route change, HTTP request or
service command is repeated. Sixteen local cases passed, including a late
snapshot, issuer loss and one common deadline. The reference build used
the actual recorded withdrawal and the next open registry revision.

P593 confirmed issuer loss handling. The subsequent board check stopped
preparation. A separate GPU reading showed 91, 90, 85 and 85 °C, beyond
the first board's 90 °C limit for admission. Both reported thermal slowdown
flags were inactive on all boards. Service remained open. The independent
C595 job saw 89, 88, 86 and 84 °C before holding the stock miner. After
38 seconds it recorded 59, 58, 54 and 54 °C. It returned control to the
stock manager and verified 401/200/200. Both subsequent board checks
passed and 45 of 45 admissions had completed at P593 archival. Thresholds
and persistent miner settings are unchanged.

## L594 and stock availability

The first withdrawal reached a timeout waiting for a local status reply.
This secondary exception obscured the initial cause. The original process
exited with its maintenance marker still present. The route was unchanged,
no gateway or model command was issued and no measurement request ran.
After the original workers had exited, an independent read established
the marker's ownership and all 48 prior admissions complete. The operator
removed only that marker. The original gateway, 401/200/200 and 52 of 52
completed admissions were confirmed by archival. No delivery was unknown.

The next build records the first exception separately and permits a fresh
status read only after a timeout before the first byte. Each attempt keeps
the 50 ms limit. The group is bounded by one second and the original
deadline. No command, HTTP operation or removal can be repeated on this
path. Fifteen isolated cases passed.

## Retirement of 1017

On 25 December the owner authorized retiring the old 1017 deployment.
The earlier instruction to retain it for local fallback is superseded.
Only stopped instances with confirmed 1017 mounts and their obsolete
artifacts were removed. The working 1214 instance retained its original
process, configuration, profiles, tokenizer and image. The stopped OBS
candidate and the independent return to C remain in place. The former
A and B comparison environments are no longer available as local targets.
Historical comparison reports describe the earlier deployment.

## L601 and the next switch on 25 December

L601 stopped before the first notice. No service command or benchmark
request was issued. A previously admitted request had an unresolved
delivery result already visible during the preceding issuer-exit test.
Two subsequent checks of the same original activation showed 67 admitted
and 66 complete, then 69 and 68. Both had zero active and pending requests.
The one unknown remains unknown. No request was replayed. The new reader
binds that exact cumulative difference to this activation alone, rejects
growth, and requires fresh gateways and benchmark requests to start clean.

Two transport checks outside initial drain could exhaust their four reads
at 0, 25, 50 and 75 ms despite a 250 ms budget. For the identified
transient TCP states the reader now takes full snapshots for at most
one second within the caller's deadline. A clean first read returns
immediately. A revoked owner or an expired observation cannot pass.

A separate pre-dispatch failure was reproduced with no model start sent.
When the client's facts check failed, the recovery code sought a missing
dispatch record. The callback now records a withheld start if the intent,
gate and stopped C receipt agree and there is no dispatch or later event.
An uncertain result after dispatch remains pending. The 9 registry,
10 transport and 7 pre-dispatch checks passed locally. An independent
virtual-clock simulation passed 11 tests. Only empty status timeouts are
eligible for another read in the deployed path.

P610 confirmed independent handling of issuer exit before closure, with
C serving, all four board checks passing and no change in the unknown
count. The two builds share the same 92 modules and the comparison
protocol remains frozen. These checks yield no inference measurements.

## L611 on TP4, observer arm

The service stopped C and started OBS on the four devices after draining
and clearing mining. The closed observer trace and all 22 OBS deliveries
were verified independently of any result from the returning C arm.
No measurement was removed. A monitoring connection failed during the
run. The local supervisor and the protected record of delivered work
survived. No control request or switch was resubmitted.

| Position | Requests | Cached input tokens per request | Prefill callbacks | Decode callbacks |
| --- | ---: | ---: | ---: | ---: |
| First | 1 | 0 | 1 | 32 |
| Warmup | 1 | 256 | 1 | 32 |
| Measured | 20 | 256 | 20 | 640 |

Each request also produced one untimed detail and one empty event.
Neither is credited as a timed decode step. All 20 measured positions
passed the frozen coverage check. Counts are engine callbacks. They
cannot establish per-GPU overlap, token ITL or the cost of the observer.

For the warmed OBS positions the median first useful text was 962.825 ms
after sending the body. Median completion was 1,293.286 ms and median full
rate was 148.46 tokens/s. The median of per-response P95 visible group gaps
was 12.903 ms. Client admission took a separate median 1,328.029 ms.
These are unpaired values pending stock controls and the matched screens.

## L611 complete, 25 December

Both arms finished. The 44 distinct requests have 44 body, capture,
acceptance and sample records. All 20 warmed pairs matched with 256
cached tokens. All 20 OBS traces covered their response to EOF. The
series is valid and fails the pilot thresholds. No concurrent mining
is authorized by this result.

Admission was 6.51% longer at the paired median. Of the 76.230 ms mean
difference, 76.229 ms fell between HTTP 100 and body release, before any
decode of that request. The paired median of the maximum visible group
gap increased by 7.63%. The first group transition was longer in 18
of 20 OBS positions. It produced 16 of the 20 OBS maxima and 5 of the
20 C maxima. Adjacent C/C pairs failed two screens as well. A repeat
must isolate control variance and admission overhead before attributing
this difference to the logger. No outlier was removed.

The independent resident restored C and the original gateway. A boolean
summary recorded false because the successful model finish returns a
string and the caller checks object identity with boolean true. The raw
flag was retained. A fresh check reconciled the unique intent, effect,
actual running C instance, stopped OBS, stock protection and all four
boards. The access checks returned 401, 200 and 200. After the temporary
image was archived, seven of seven new admissions were complete with
zero pending, active or unknown. The spent slot was released.

### Fixed order · OBS then C

Positions 0 and 1 are the first request and warmup. Positions 2–21 are measured.

| Check | Result | Failed checks |
| --- | ---: | ---: |
| Measurement | Pass | — |
| C/C | Fail | Adjacent · After first text, proxy, tokens/s, Adjacent · Maximum group gap, ms |
| OBS/C | Fail | Admission, ms, Maximum group gap, ms |
| Combined | Fail | See individual checks |

| Coverage and cache | Observed |
| --- | ---: |
| Covered OBS measurements | 20 / 20 |
| Matched cache counts | 20 / 20 |
| C measured cached token counts | 256 |
| C cache miss positions | 0 |
| OBS measured cached token counts | 256 |
| OBS cache miss positions | 0 |
| Cache mismatch positions | — |
| Uncovered OBS positions | — |
| Errors or incomplete requests | 0 |
| Measured OBS callbacks · prefill | 20 |
| Measured OBS callbacks · mixed | 0 |
| Measured OBS callbacks · decode | 640 |

| Context | C first | OBS first | C warmup | OBS warmup |
| --- | ---: | ---: | ---: | ---: |
| Cached tokens | 0 | 0 | 256 | 256 |
| Visible groups | 33 | 33 | 33 | 33 |
| Tokens in first group | 1 | 1 | 1 | 1 |
| Admission, ms | 1294.907 | 1385.286 | 1164.785 | 1290.176 |
| First text from send, ms | 1568.523 | 989.878 | 1107.109 | 1103.809 |
| Completion from send, ms | 2124.318 | 1396.098 | 1465.207 | 1419.906 |
| Full rate, tokens/s | 90.382 | 137.526 | 131.039 | 135.220 |
| After first text, proxy, tokens/s | 345.451 | 472.649 | 536.165 | 607.408 |
| Group gap P95, ms | 21.667 | 14.857 | 17.395 | 12.702 |
| Maximum group gap, ms | 33.622 | 28.982 | 19.647 | 17.916 |
| First text from start, ms | 2863.430 | 2375.164 | 2271.894 | 2393.985 |
| Completion from start, ms | 3419.226 | 2781.385 | 2629.993 | 2710.082 |
| After first group, actual, tokens/s | 356.767 | 570.161 | 539.823 | 612.622 |

#### Measured arms

P95 uses nearest rank. Parentheses give positions of extrema. All observations remain included.

| Metric | C median | C P95 | C min – max | OBS median | OBS P95 | OBS min – max |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Admission, ms | 1240.657 | 1294.966 | 1207.116 (5) – 1331.428 (12) | 1328.029 | 1375.957 | 1260.895 (16) – 1390.280 (4) |
| First text from send, ms | 1075.655 | 1182.532 | 814.051 (15) – 1349.130 (21) | 962.825 | 1072.077 | 810.236 (16) – 1082.842 (15) |
| Completion from send, ms | 1459.148 | 1613.816 | 1217.981 (14) – 1697.490 (21) | 1293.286 | 1402.258 | 1106.004 (16) – 1406.522 (8) |
| Full rate, tokens/s | 131.587 | 151.571 | 113.108 (21) – 157.638 (14) | 148.459 | 171.641 | 136.507 (8) – 173.598 (16) |
| After first text, proxy, tokens/s | 495.111 | 568.617 | 378.184 (15) – 619.449 (17) | 582.431 | 651.834 | 490.661 (18) – 652.428 (3) |
| Group gap P95, ms | 16.816 | 18.688 | 12.283 (17) – 21.047 (13) | 12.903 | 20.360 | 9.559 (16) – 21.908 (6) |
| Maximum group gap, ms | 18.470 | 27.185 | 12.859 (17) – 27.429 (11) | 20.156 | 23.378 | 14.314 (11) – 23.737 (6) |
| First text from start, ms | 2325.076 | 2436.985 | 2070.070 (15) – 2586.492 (21) | 2293.319 | 2401.383 | 2071.130 (16) – 2435.995 (15) |
| Completion from start, ms | 2717.007 | 2863.585 | 2505.713 (7) – 2934.853 (21) | 2623.705 | 2736.611 | 2366.898 (16) – 2748.787 (15) |
| After first group, actual, tokens/s | 512.758 | 572.784 | 380.192 (15) – 639.465 (17) | 590.117 | 656.617 | 495.900 (18) – 658.878 (3) |

#### Paired ratios

Each cell shows median / P95 / min–max. The design has 20 OBS/C pairs and 10 pairs per C/C check from the same C arm.
Adjacent compares second over first. Drift compares the last ten over the first ten.

| Metric | OBS/C | C/C adjacent | C/C drift |
| --- | ---: | ---: | ---: |
| Admission | 1.0651 / 1.1069 / 0.9959–1.1237 | 0.9762 / 1.0081 / 0.9552–1.0081 | 1.0005 / 1.0803 / 0.9798–1.0803 |
| First text from send | 0.8797 / 1.1771 / 0.6924–1.3302 | 0.9669 / 1.1675 / 0.8392–1.1675 | 0.9320 / 1.2794 / 0.7933–1.2794 |
| Completion from send | 0.8833 / 1.0559 / 0.7243–1.1220 | 1.0035 / 1.1448 / 0.8485–1.1448 | 0.9523 / 1.1695 / 0.8537–1.1695 |
| Full rate | 1.1321 / 1.3490 / 0.8913–1.3806 | 0.9967 / 1.1786 / 0.8735–1.1786 | 1.0501 / 1.1714 / 0.8551–1.1714 |
| After first text, proxy | 1.2218 / 1.4329 / 0.8960–1.6231 | 0.9288 / 1.1511 / 0.6681–1.1511 | 0.9922 / 1.1396 / 0.8380–1.1396 |
| Group gap P95 | 0.8033 / 1.3187 / 0.5743–1.5889 | 1.0470 / 1.3595 / 0.7525–1.3595 | 0.9905 / 1.2221 / 0.7624–1.2221 |
| Maximum group gap | 1.0763 / 1.4280 / 0.5218–1.5855 | 1.1199 / 1.5832 / 0.6309–1.5832 | 0.9101 / 1.1788 / 0.6613–1.1788 |
| First text from start | 0.9782 / 1.0943 / 0.8630–1.1768 | 0.9607 / 1.0613 / 0.9231–1.0613 | 0.9833 / 1.1288 / 0.9175–1.1288 |
| Completion from start | 0.9693 / 1.0663 / 0.8586–1.0788 | 0.9846 / 1.0738 / 0.9163–1.0738 | 0.9947 / 1.0917 / 0.9333–1.0917 |
| After first group, actual | 1.1980 / 1.4378 / 0.8755–1.6280 | 0.9426 / 1.1799 / 0.6665–1.1799 | 1.0205 / 1.1415 / 0.8386–1.1415 |

The final three rows are descriptive. The proxy uses 192 tokens from first text to completion. The actual rate uses the remaining tokens from the first to the last group. Group gaps do not establish token ITL. Fixed order limits causal attribution.

### L611 admission timing and transport

A read-only check of the sealed receipts split admission at the timestamp
taken immediately before the durable send intent. All 20 warmed pairs
remain in the calculation. Positive differences mean more time in OBS.
The **means** of the paired differences add up. The medians do not.

| Interval | C median, ms | OBS median, ms | Mean paired difference, ms | OBS slower out of 20 |
| --- | ---: | ---: | ---: | ---: |
| Client start to HTTP 100 | 2.080 | 2.006 | −0.0067 | 9 |
| HTTP 100 to timestamp before intent | 863.064 | 935.928 | +59.1882 | 17 |
| Timestamp before intent to body write start | 373.310 | 395.623 | +17.0409 | 16 |
| Body write | 0.084 | 0.091 | +0.0079 | 14 |
| Total admission | 1240.657 | 1328.029 | +76.2304 | 19 |

Between HTTP 100 and body write start the mean excess was 76.2291 ms.
The latter part includes the durable write, final checks, local IPC and
scheduling. These receipts cannot separate those costs. The difference
precedes generation of this response. The next comparison needs time
boundaries inside the checks and a matched stock control. The original
decision stands.

The [separate SSH incident report](TRANSPORT616.md) covers the simultaneous
loss of remote visibility. The guest continued the series independently.

### L611 return confirmation

The guardian used an identity comparison against boolean true. The normal
paired return path yields the string `verified-open` after verifying service
and recording access. This explains the false confirmation flag despite a
recorded return effect. The original flag and the failed quality screen
remain unchanged.

A local reporting correction preserves the existing boolean path and
recognizes that exact string only with a matching paired return. It checks
the operation seal, return intent and effect, saved gateway image and the
restored owner's release and opening records. It performs no service action.

Offline rendering of both proof and live packages kept all 92 modules and
the service payloads identical. A read-only replay on the closed receipts
accepted the exact successful value with matching evidence. It rejected
nine wrong values, eight missing records, seven altered fields and one
contradictory return. This tests the interpretation of saved evidence.
The corrected reporter has not run in a new hardware window.

### L611 location of the largest visible pause

GAPCAUSE619 checked the saved timestamps of all 40 measured responses.
The first visible interval ran from one to seven cumulative output tokens
in all 20 matched pairs. Its median was 15.439 ms in C and 19.977 ms in
OBS. The median of paired differences was +3.945 ms, with 18 increases
and two decreases. The first interval was the longest in 16 of 20 OBS
responses and five of 20 C responses. There were no tied maxima.

One pair had different later group boundaries. C reported counts 97, 103,
109 while OBS went from 97 to 109. The three intervals without a matching
counterpart remain in the maxima. Position-specific comparisons omit only
those unmatched boundaries and use no interpolation. The resulting median
OBS/C maximum-gap ratio is still 1.0763.

This retrospective check locates the difference at the client. It cannot
assign it to the observer, the first decoding step or the delivery path.
The earlier C/C variability and fixed order still preclude that inference.
The [single-load stock control](https://github.com/Dest1k/neuro/blob/919caa08bab0723971c1b4d0ef228eeddd3f9cdb/docs/gb202-control618-20261225.md)
has been specified and tested offline. No further hardware run was used.
