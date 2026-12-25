# One passive run with the normal C service

Use the accepted [r43/1214 C with the 256 MiB indexer](../../../../docs/inference-pair-service-20261218.md).
Its December 18 inventory name is **Q**. Resolve the saved identity from the
current operator record. Older experiments used C for an earlier variant and
returned to A. Those recovery targets, old grants and window durations do
not apply here.

## Minimum change

Keep the normal service, coordinator, device protections, existing launch
lock, delivery drain and stock miner management. Use a reversible logger
setting in the existing launcher if it already supports one. The archived
Q startup uses a fixed container command, environment and mount list.
Changing a service environment variable alone does not insert the logger
into that container. Leave the original instance and its artifacts intact.
When the settings are fixed, stage one **stopped** temporary copy of Q
with the same image, 256 MiB limit, TP4, cache state, model, access controls
and device, IPC, network and resource settings. Keep writable trial data
separate. No additional inference service or concurrent model is required.

[boot400.py](boot400.py) is a small entrypoint for that copy. Supply the
checked [KIT1 directory](README.md) and this file read-only. Set the
entrypoint to the existing Python 3 interpreter and pass the following
argument vector. Preserve the original argument boundaries.

```text
-IB /opt/boot400.py /opt/kit1 <original Q Config.Cmd elements>
```

Set a fresh private `NEURO_BRIDGE244_CHANNEL`, a positive
`NEURO_BRIDGE244_GENERATION`, `NEURO_CAPTURE_SECONDS` to cover load,
warmup and measurement, and `NEURO_CAPTURE_PATH` to a new file in a
private results directory. The capture duration does not govern recovery.
Keep statistics enabled and preserve existing plugins. No installation,
package replacement or model source change is needed.

An abstract Unix datagram socket belongs to the network namespace. The
existing IPC setting alone cannot connect a reader outside the container.
The entrypoint binds the socket before starting the model, forks one CPU
reader, then replaces itself with the usual `vllm serve` command with
iteration details enabled. Manager signals still go to the model process.
There is no second reader or reconnect. Check that the selected frontend
loads the plugin. A missing writer leaves observation coverage unknown.

## Switch and measure

Astra alone operates the site. Before restricting access, verify independent
automatic return to the exact saved Q on loss of control, including a full
cold-load reserve. Use the existing maintenance notice. Drain through
delivery and verify isolation. Stop miners, check protections on each GPU
and measure clean C. Transfer the single service role only after the prior
instance and pending starts are clear. A confirmed model answer is required
after a switch or return. On failure restore C and normal management. Verify
service and reopen promptly. Resolve an uncertain effect before another
dispatch. An observer or model process is never its own recovery authority.

Read complete NDJSON lines from the private report, including the last
measurement interval, before teardown. The initial bound event supplies a
common monotonic origin. Nonempty one-second slices use the same reader,
sequence checks and origin. Each slice's elapsed time is cumulative from
bind. Do not sum elapsed times. Slice boundaries reset run and gap summaries.
Do not infer continuity across them. Exclude warmup, ambiguous boundary
runs, missing timestamps, omitted runs and invalid spans from attribution.
A slice ending at its deadline is normal. Silence is unknown. Use the
[matched service comparison](LIVEC386.md#measuring-the-observer) for first
content, visible stalls, throughput and completion. On success proceed to
the controlled joint trial. This reader cannot authorize mining.

[ROUTE394](https://github.com/Dest1k/neuro/commit/3a73286b54072e04932a047401201f55e1a1a5de)
traces scheduler details to the first frontend with output. The archived
metadata establishes four tensor ranks but no effective API process count.
Record that count from the actual launch when available. With several
frontends a single logger can miss steps. Report observed phases without
claiming complete coverage. A callback is not proof of GPU overlap.

## Evidence

[Two local tests](test_boot400.py) used the actual plugin and socket with
a stand-in executable. They observed one synthetic prefill and one synthetic
decode, preserved the argument vector and prior Python path, and refused
to overwrite a capture. No model or GPU was used. The existing ADAPTER396
fixture exercised independent recovery locally. Its simulated service
effects cannot establish automatic restoration at the site.

## Two containers and one existing service

[STOCK402](stock402.patch) adapts the December 18 `pairwindow.py` in a
private copy. The archived operator snapshot matches the original
`pin_guard.py` and `driver3.py` byte for byte. Neither changes. The service
and coordinator both use the name `server-model`. Only stopped containers
exchange that name. Return uses the saved Q identity even after a confirmed
stop in the middle of the exchange. There is no path to promote OBS.

Astra supplies the original verified Q pin, the stopped observer pin from the
same image, the existing service and coordinator adapter, the operation's
absolute boot-clock deadline and the full cold recovery reserve in seconds.
The archived site wrapper still names A and is unsuitable as-is. The two
slots outside the service role are `preserve-q-1214` and `preserve-obs-1214`.
Keep the saved pin independent of the trial inventory. Verify the 256 MiB
environment separately since the stock pin covers mounts, command,
entrypoint, devices and IPC, but omits environment variables.

Use the existing Q service state with its actual owner and generation.
The measurement leg is `switch("Q", "OBS", required_seconds)`. The normal
return is `switch("OBS", "Q", 0)`, followed by `commit("Q", proof)` only
after Q answers. The independent handler can use `return_from_hold` with
the observed layout after confirming release. If a dispatch outcome is
unknown, reconcile the actual job and role first. A late acceptance reply
from Q cannot justify another stop.

The [local replay](test_stock402.py) checks source digests and applies the
patch only in a temporary directory. Set `NEURO_STOCK_SOURCE` to the root
of the three operator archives and run `python3 -IBS test_stock402.py -v`.
All seven checks passed, including a round trip, return from a verified
hold, missing replies for both starts, a foreign slot, insufficient budget
and the wrong Q. The simulator used the real pin guard with fake service,
coordinator and container I/O. It does not arm the site recovery timer,
test a cold model load or establish service readiness.

[CALENDAR398](https://github.com/Dest1k/neuro/commit/20d52976345ab24d4d514100fdfc9b42a538c1d6)
gives the later break-even comparison. Divide the positive deficit in
accepted work, counting transition costs once, by verified decode wall
time merged across clients. Missing coverage cannot establish a numeric
threshold. This estimate has no bearing on whether to run the passive test.

## Operator adapter

Sol identified two incompatible paths in the older adapter. Its second
start-budget check reserved two starts even for Q. Its stop handler could
rewrite a pending start before the stock guard saw it. [STOCK405](stock405.patch)
changes the December 18 `pairh.py` adapter in the working copy. It requires
one remaining start for Q, two for OBS, and keeps the original pending
record until the operator reconciles the command. The existing Q service
has an owner and no trial ticket.

Use the current operation directory and its two pins. Create a controller
for the intended target with the same independent `baseline`, `deadline`
and `reserve` on both legs. Keep the existing operator lock over a leg.
Use the normal maintenance and delivery path. The historical commands
for A, P, Q and the old access-file switch were removed from this copy.
The Q-only service completion check remains. The operator must supply
current site evidence, paths, service bindings, readiness checks and
independent recovery. Do not execute a historical window or load its
grants, snapshots or fixed host identities.

[Five additional CPU cases](test_stock405.py) exercised the adapter class
methods with fake I/O. The last slot restored Q, the same slot refused
OBS even at dispatch, an unresolved start kept its pending record, the
running Q used its original owner and an inconsistent target failed
before stop. Run with the same archive setting as STOCK402. No live
service, access, timer or GPU operation was exercised by these tests.

## Current delivery and model response

Apply [stock414.patch](stock414.patch) after STOCK405 in the private copy.
Pass one [Service](service414.py) to both controllers and to
`finish_service`. It replaces the historical TCP check and fixed drain
flags. Each decision reads the authenticated registry, checks the same
closure interval, generation, revision and historical unknown count, and
requires zero active and pending work. The separate coordinator and
uncovered-path checks remain mandatory.

Use the current LIVE19 `Barrier` after the operator has verified its own
closure and drained the accepted requests. Use the actual authenticated
`read3`, a callable checking direct paths and outstanding work, and two
different client plans frozen before dispatch. The existing operator
ledger must bind the operation and requests across process loss. An
in-memory plan cannot authorize a retry or replace independent recovery.

The operator callback `probe(target, cid, inv, until, entry, body)` receives
an absolute boot-clock limit in nanoseconds. It owns one planned LIVE19
client. Call `body(rid, hold)` after HTTP 100 and verified HOLD, before
writing the body. Return the actual client exit event and the independent
service checks bound to this container and invocation. The service
requires the planned 371/192 synthetic stream, both digests, delivery
through EOF and gateway completion. A rejected answer can drain without
receiving service credit. An unknown exit must be reconciled separately.
The host checks the same spent activation, process and container on return.

Keep the separate measurement cohorts on their existing witness.
Pass each settled cohort to `after_measurement` before the next switch.
Unexplained extra admissions invalidate the handoff. Preserve the verified
operation state for the independent handler. Never synthesize a fresh
open snapshot on recovery.

With `NEURO_STOCK_SOURCE` and `NEURO_CLOSED_CONTROL` pointing to the private
archives, `python3 -IBS test_service414.py` passed 24 cases. These include
two archived B64 client reports checked against their precommitted plans,
a delayed registry completion, a bad answer followed by Q, and rejection
of a changed service process. The host tests used fake I/O. No live model
or independent site return was established by this replay.

### One client during the stock switch

[Client415](client415.py) connects the existing HTTP transport to the
body callback of Service414. Use the already frozen entry, the absolute
operation cutoff and the separate short HTTP marker deadline. Pass the
existing client socket, serialized bytes and verified HOLD function.

```python
request = Client(entry, until_ns, marker_until_ns)
report = request.run(exchange, handle, headers, payload, hold, body)
```

The client checks the planned request ID and payload digest before
writing. The transport must parse a complete HTTP 100. Only then can
`hold(interim_ns)` and `body(rid, True)` approve sending the body. If
the client is a child process, use the existing handoff to call the
witness in the parent. A forked copy cannot advance the parent's state.
Before exchange takes ownership, the caller closes any rejected handle.
After transfer, exchange closes it. A failed or ambiguous call spends
the client. The operator ledger still owns cross-process deduplication.

The return value is the transport report only. The operator independently
checks the real process exit and the additional service evidence for
Service414. Do not infer model readiness from a successful HTTP exchange.

[Eleven local tests](test_client415.py) passed with `NEURO_SERVICE_SOURCE`
pointing to the private service copy. Three used the unchanged client
parser on an in-memory stream. A partial HTTP 100 and a denied HOLD
both prevented the body. A fragmented HTTP 100 followed by loss of the
model response sent the body once and rejected reuse. No site traffic,
hardware measurement or service restart occurred in these cases.

## SLICETIME403 integration result

On December 24 Astra checked [the submitted parser](https://github.com/Dest1k/neuro/commit/3a78eb308f9b6eacff970be9974ad757c13e6379)
against the [boot400 fixture](test_boot400.py). All 11 submitted tests
passed. The real KIT1 socket and plugin with a stand-in CLI produced one
prefill and one decode callback. Splitting the recording exactly at the
first decode timestamp gave one prefill on the left and one decode on
the right. Both counts were retained with incomplete coverage. The last
callback had expired by the end of the slice (350 ms freshness limit).
Omitting the final line also produced `truncated`. Do not extend a window
to wait for a capture footer. Keep the complete lines and record the
limited coverage.

The query uses offsets from the bound MONOTONIC origin. The LIVE19
client defaults to BOOTTIME. Take the measurement boundaries on the
observer clock or use a measured conversion including its uncertainty.
Keep the client comparison separate if this mapping is missing.

Four counterexamples need correction before relying on the original
parser for quantitative attribution. Times below are relative nanoseconds.

| Input | Observed in 3a78eb3 | Required interpretation |
| --- | --- | --- |
| The submitted example uses one packet at both 300 and 350. Query [301,349). | Upper bound −1 | Reject a singleton with different endpoints. |
| Two decode packets, phase totals declare two prefill packets. | Exact decode count of two | Reject the disagreement even when totals match. |
| Exactly two decode callbacks at 200 and 350. Query [225,275). | A 50 ns decode envelope with zero possible packets | No callback in the selected window. With three packets the range would be zero to one. |
| A report ends with outcome `stop` and no footer. | Exact coverage | The current producer exits unsuccessfully on any outcome other than `deadline`. Keep coverage incomplete. |

These are offline cases. They establish neither hardware phase durations
nor service impact. The correction stays independent of the physical
trial. Preserve the original aggregate records for subsequent analysis.

## BOUNDS407 replay on December 24

Astra verified the [corrected parser](https://github.com/Dest1k/neuro/commit/de1c1ea792e94b142fcc29da34ee04ab7aef9a36)
on the research branch. All 16 unit tests passed. Replaying the four
cases above rejected the invalid singleton and mismatched phases,
returned `no_data` for two spanning endpoints and `bounded` (0–1) for
three packets, and kept `stop` incomplete. Declaring three omitted runs
with only one missing packet also failed as required.

A separate enumeration covered all 251 nondecreasing sequences of one
through five timestamps in {0, 1, 2, 3, 4}, including ties. For each
sequence the input retained only the first timestamp, last timestamp
and count. In all 3,765 half-open windows with integer boundaries from
0 through 5, the observed bounds enclosed the count computed directly
from the full sequence. No phase appeared with a zero upper bound.

The unmodified KIT1 fixture and stand-in CLI again produced one prefill
and one decode callback on opposite sides of the split at the first
decode timestamp. Both slices of the recording stayed incomplete due
to expiry. Removing the footer added the truncation flag and preserved
the decode count. Use this revision for offline counts of retained
callbacks. Per-slice gap history resets, so even exact counts leave
continuity across slices unproven. GPU overlap and service impact
require their own measurements.

## Stopped observer on the target, December 24

Sol prepared one stopped observer container from the verified TP4 Q
configuration with the 256 MiB indexer, KIT1 and boot400. The two writable
caches were copied separately. The first verification rejected different
representations of empty DNS settings and the default OOM protection.
Sol reconciled the returned container identity and checked the existing
instance after correcting the comparison. The check did not require a
second creation. The accepted observation showed the observer in the
created state with zero starts, and Q still serving under the original
process and service owner in generation 57.

Astra verified the 50 entries of the private operator manifest and matched
the observed and reconciled pins against the final record. The operator
reported 101 local tests. The guest timer interface was available through
libc. Independent return was still unarmed at this checkpoint. The grant
ledger, access and service were unchanged. There was no GPU grant, model
switch, callback capture or observer performance measurement in this result.

## Reading the first two acceptance streams

The serial gateway plan reserves one request for OBS and another for the
return to Q. Never reuse either request for a separate experiment. The
exit bookkeeping timestamp includes work after the client exits. Retain
the original client event with its own exit time and filtered stream
report privately. Exclude credentials, headers, text and user data.
Missing telemetry cannot justify retrying a request or delaying recovery.

[serial417.py](serial417.py) reads those two reports after the caller
has verified service acceptance, activation identity, operation seal,
request plans and the common boot. Call `captures` with that independent
evidence. The result includes first useful content, time from HTTP 100 to
body release, time from completed body send to first content, full client
time, delivered tokens per second and gaps between visible output groups.
The full duration includes admission. Neither the post-send interval nor
the time waiting for body release isolates model computation or observer
cost. Missing group evidence leaves the corresponding metrics unknown.

OBS runs first. With one request per activation the output is descriptive.
Subtract Q only for matched recipes, warm states and observed prefix hits.
There is no pilot pass, individual ITL, causal overhead or tail acceptance.
The matched clean-first comparison above remains separate.

For the observer window only, `phase_bounds` uses the timestamp origin from
the same bound record. Supply [ALIGN416](https://github.com/Dest1k/neuro/commit/e481ecd5e93c91f8be4914fc804a68ed847274fe)
as `align=analyze_client_window` and a verified common clock domain. Without
evidence of the same boot and time namespace, pass no domain and retain
only the client comparison. Never assign a common label merely because
the timestamps are close. Use the inner and outer windows to bound
callback attribution from client body through EOF. Preserve gaps and
truncation. These are callback counts, with no claim of GPU overlap.

[Ten local checks](test_serial417.py) passed, including a synthetic
clock-mapping fixture using ALIGN416 and BOUNDS407, swapped roles,
elapsed-time boundaries, cache mismatch and gaps in group evidence.
The two archived B64 controls were checked individually. They did not
constitute an OBS/Q pair. For the optional fixtures set
`NEURO_CLOSED_CONTROL` to the private B64 control directory and
`NEURO_ALIGN_SOURCE` to the directory containing align416 and slicetime403.

## CAPTURE417 on December 24, 2026

Sol exercised loss of both the controller and worker on the target with
access open. The independent handler confirmed the original running Q
in **1.685 s** from the trigger. Both process groups survived under
their parents through handler exit. Network rules matched before and
after process loss in an isolated namespace. The first snapshot left
cleanup unconfirmed. A later read found all three temporary units and
groups gone, with no remaining main processes, runtime directory or
test table on the live network.

The gateway stayed open. The same Q generation continued serving and
OBS remained in the created state. No model request, GPU grant or switch
occurred. Cold restoration remains unmeasured. The plan reserves 4,460 s
for that path. The live recovery handler was still unarmed at this point.

The operator now retains the original client exit event, filtered report,
activation binding and paired clock readings for each role. The local
suite passed 71 new checks and 218 regressions. Only synthetic records
reached the paired analysis. Prefill, decode and service impact remain
unmeasured.

Six partial protection reads plus final checks took 2.268 s on open Q.
The live path through HTTP 100 and body authorization performs at least
six full checks inside a three-second interval. The sample omitted live
rule and process checks, slot publication, journal writes, client startup
and the HTTP exchange. It establishes no time margin for body release.

### Remaining failure case before closing access

If the worker disappears after a start or stop intent but before the
outcome is saved, recovery stops at an unresolved command. Keep a single
independent owner of that command through durable completion. Reconcile
any lost reply against the exact instance, activation and completed
service job for the current operation. Exclude late or competing starts
before returning to Q. Never replay an uncertain command. Verify this
failure case before restricting access, then use the existing OBS
instance and confirm real model responses after switching and returning.

## SETTLE419 on December 24 and ABORT420 on December 25, 2026

Sol exercised a lost service reply on the target while access stayed
open. The independent command owner recorded one stop, observed job
creation and removal, and saved the matching successful outcome after
both initiators disappeared. The 21.939 ms from loss to recording apply
only to the temporary sleep service. A later read confirmed removal of
all four temporary services, their processes, groups and runtime directory.
The original Q remained ready with its original owner. OBS stayed in the
created state. Sol reported 96 passing local checks. There was no live
switch, model request, observer measurement or armed model recovery.

A separate offline test reproduced a recovery failure in the deployed
handler source. A serial control received HTTP 100, then its first read
returned EOF. No body reached the model stand-in. The gateway counted
one more admission and one more unknown outcome, with no new completion.
It returned HTTP 503 to the second control intended for the Q check.

### A narrowly scoped cancellation

[ABORT420](../window238/abort420.py) takes the exact WINDOW238 result
as bytes. It builds and compiles the candidate in memory. It performs
no installation. For the first authenticated serial position only, a
clean EOF on the first read after HTTP 100 exits before decoding,
reserving or forwarding a body. The gateway records cancellation after
clean shutdown and a final check of the token, plan, generation, window
and absence of pending completions. A partial body, reset, timeout, lost
binding or failed cleanup still leaves the control unresolved.

The spent ID stays spent. The normal three-second authorization checks
remain in force. The next request needs its own fresh authorization
under the same serial plan. The status shape stays unchanged up to the
first cancellation. For the rest of that gateway process, it also carries
the cumulative count `cancelled` and the most recent `cancelled_slot`,
the SHA-256 of the compact JSON encoding of the authenticated ASCII
slot string. The status carries no request ID or content. Accounting is
`admitted = active + completed + unknown + cancelled`.

Update strict readers together. A first position alone cannot identify
OBS. The operator must match the cancellation to the original OBS slot,
request, activation, denial and retired client, with no body release.
Require one new admission and one new cancellation in the same drained
window, unchanged completion and unknown counts and zero active and
pending work. Give no service credit for cancellation. Any mismatch
leaves recovery unresolved. Preserve the existing gateway and verify
independent return before making the change on the target.

[Offline checks](../window238/test_abort420.py) passed 29 cases with
the private GATEWAY102 fixtures, including 15 existing handler tests.
The original builder suite passed 10 more. A separate in-memory run
passed two consecutive windows through Sol's status transition checks.
Each cancelled control allowed only the other member of the pair.
A mismatched slot digest, duplicate transition and changed unknown count
were rejected. The backend was a stand-in throughout. Actual operator
integration, cold return and inference impact remain to be verified.

To reproduce the handler cases, set `ABORT420_FIXTURES` to the private
directory with the pinned gateway base, pair encoder and handler fixture.
Run `python3 -IBS -Werror test_abort420.py` from `window238`.

## BOUNDARY421 on December 25, 2026

[Khan's counterexample](https://github.com/Dest1k/neuro/commit/a65bfb4312ac6ef284680a1fcf8dcbe8d5e0f026)
rules out issuing the final body permit before HTTP 100. A mandatory
revocation can intervene before use. Keep the final decision with the
exchange owner and retain the original three-second deadline. Preparing
immutable inputs early is fine. The activation, hold and protection
state can change. They need a fresh check. Moving the decision alone
cannot reconcile a clean first-read EOF in the stock gateway.

[Seven offline cases](../window238/boundary421.py) exercise the pinned
operator's grant callback, one-time journal writer and parent send
sequence. Run `python3 -IBS boundary421.py PRIVATE_OPERATOR_FIXTURE_DIR`
with the two source fixtures. The clock, protection flag, journal and
local channel are substitutes. The harness stops at the local B signal.
It has no live client, gateway, service or GPU.

| Injected condition | Body intent recorded | B reached mock channel |
| --- | --- | --- |
| Protection already withdrawn | No | No |
| Normal path | Yes | Yes |
| Protection withdrawn during journal write | Yes | Yes |
| Protection withdrawn after callback | Yes | Yes |
| Marker expires during journal write | Yes | No |
| Marker expires before the send timeout is set | Yes | No |
| Local send raises before transfer | Yes | No |

These observations concern ordering only. They measure neither body
transmission nor latency. The owner must order the last revocation
decision and one-time release together. The journal and local channel
can fail separately even under a lock. Keep the request ID spent.
A recorded intent alone proves neither transmission nor delivery.
The ABORT420 denial path deliberately excludes a recorded body intent.
If intent exists but the client outcome is missing, preserve uncertainty
unless independent evidence resolves the exact exchange. Never infer
delivery from the service job, replay the request, or omit verification
of Q. Loss of the initiator after a valid grant still requires finishing
the accepted work.

## ABORT420 integration on December 25, 2026

Sol reported 86 local tests in ten files. Astra verified all 30 manifest
entries and reproduced the SHA-256 values of the 14 assembled operator
modules in memory. In the integrated fixture, the gateway recorded one
admission and one cancellation, no change to completed or unknown, and
zero active and pending requests. The second serial position received a
stand-in Q reply. In a separate local socket test with the real child
client, revocation after recording intent yielded only headers through
EOF. An ambiguous send leaves the request spent and unresolved.

On the target, Sol confirmed the installed gateway source and built the
candidate in memory. Two status reads took 1.281 and 1.271 ms. Those
durations cover status reads alone. Access remained open, the original
Q was ready, and OBS stayed in the created state. No candidate was
installed, recovery armed, or model request made.

### Returning the gateway while Q is unchanged

The first reopening can precede the model journal link. The old gateway
guard stops at that reopening. The local replacement guards the first
closed interval and the path after a verified model return. It still
refuses the open interval without a model link. A second case arises
when the model guardian confirms preservation without any switch.

Use a shared return path for proven unchanged Q. Exclude a late model
start under the operator lock, check the exact Q activation and gateway
images, give the standard notice and drain all accepted requests before
the one return command. Missing acknowledgments cannot prove preservation.
Never synthesize a model reply or race a model recovery already in progress.
At this stage Sol was integrating this step. Live automatic return was still unverified.

### Withdrawal before publication of the trigger

[This offline reproduction](../window238/withdrawal423.py) isolates one
ordering case in the pinned local grant. Run it with
`python3 -IBS withdrawal423.py PATH_TO_SEALED_PERMIT421_PY`. The process
uses a temporary directory, an in-memory journal, a mock channel and a
simulated child exit. It makes no site calls.

The guardian publishes its withdrawal marker before the trigger record.
With both visible, a denied grant captures a sample and retains the
failed decision and client exit. With only the marker visible at denial,
the same code suppresses B but misses all three observations, even if
the trigger appears before reaping. Both schedules issue zero sends.
The missing evidence can block return after intent. A fix must preserve
the immediate veto and let the denied path bind the eventual trigger
before accepting an exact zero-body proof. A missing trigger, an attempted
send or an ambiguous client outcome cannot establish cancellation.

### UNCHANGED422 and WITHDRAW423 · 25 December

Sol connected the local gateway return code to the independent process
for all three cases of unchanged Q. A withdrawal now vetoes B immediately
and can bind the later trigger within the original three seconds. Sol
reported 137 local tests passing. Astra verified all 64 manifest entries,
rebuilt 36 modules in memory with matching digests and ran eight withdrawal
tests successfully.

The local tests used simulated service commands and temporary files.
A matching JobNew and JobRemoved pair with a successful result and the
expected effect survived loss of the command replies. Two cases still
left the gateway stopped in the simulation.

- Losing the stop reply and part of the job evidence left no attributable
  stop result. The gateway was inactive. Neither exchange nor start ran.
- Losing the exchange confirmation left the files swapped without a start.

On the target, an initial check stopped at a missing module import. After
linking the module, Sol confirmed unchanged Q and normal access checks.
At 00:56:20 MSK a temporary service retained its timer and subscription
after its initiator exited. It exited successfully and was removed. The
four-phase rule test ran in an isolated loopback namespace. The revised
timing plan received syntax and profile checks only. Live access stayed
open. No production recovery was armed and no observer run took place.

### RESTART424 · isolated service trial

Test exchanging the verified files while the old process still serves,
then issuing one normal restart of the same unit. Check for live file
reloads, conflicting jobs and automatic restarts first. Distinguish the
two file identities and digests from the running activation. Reconcile
a lost reply against the new activation, socket owner, configuration
and actual route response. Never replay a command with an unknown outcome.
Budget both 90-second service phases and margin separately from the cold
model recovery reserve. Independent return on control loss still needs
demonstration before restricting access.

### Transfer and control timing · 25 December

Sol released the site after a single isolated service restart. The
initiator exited after the exchange, the command reply was discarded
and the resident had no event subscription. The test recorded a new
activation, process, generation and socket owner. The old process still
answered after the file exchange. The test used no model requests and
removed the temporary services. The live inference gateway stayed on C.

Astra checked the operator ledger and acquired the exclusive guest lock.
The normal model was running with its saved pin at generation 57, access
was open and OBS remained created. The operator check made no changes.
The isolated restart does not establish a working end-to-end return yet.

For the next matched build, [the client and temporary gateway](../window238/handoff425.py)
share one absolute ten-second handoff limit. Apply the gateway edit to
ABORT420 so the temporary image retains cancellation evidence. Applying
it to C would omit that evidence. The builder rejects C and mixed builds.
The normal C image stays unchanged.

[The operator](../window238/operator425.py) uses the original BOOTTIME
stamp and proceeds immediately when ready. The body must finish sending
strictly before the marker. Expiry never extends an earlier safety cutoff.
A review in LIMITS426 caught a dependency on the old marker plus 17 seconds.
The overall exchange still ends at the earlier of the outer deadline and
stamp plus 20 seconds. The client leaves one second for exit. The marker
does not truncate delivery of an accepted request. Revocation, hardware
freshness, drain, spent IDs and independent recovery remain separate.

The offline tests passed at three and four seconds and just before ten,
and rejected exact expiry, revocation and an earlier cutoff. They used
sealed inputs and simulated time. Neither model overhead nor the actual
live handoff duration has been measured by these tests.

[PHASECOST431](phasecost431.py) partitions client time from start through
close and computes unused handoff time at the **end** of the body send.
[FLOW428](flow428.py) summarizes contiguous intervals of guaranteed device
overlap. A gap means overlap was unconfirmed. A missing rank cannot establish
a four-way interval. Neither metric measures work credited by the pool.

## LOAD433 · 25 December 2026, 01:28 MSK

Astra verified the handover after Sol released the site. No live operation
was pending. Sol's earlier single restart on a separate service established
that a new process started after the initiator exited and its response was
lost. This does not demonstrate recovery of the production gateway.

With the operator lock held on the host, a temporary isolated process loaded
the bootstrap and all 79 modules, checked the commissioned OBS and Q pair,
the active gateway, the stock owner and the four devices in commissioned
order. It verified the maintenance route syntax without submitting rules.
C stayed open at revision 46 and Q sequence 57. OBS remained stopped.
There were zero model requests, zero switches and no armed recovery.

| GPU index | Free memory (MiB) | GPU temperature (°C) |
| --- | ---: | ---: |
| 0 | 5643 | 89 |
| 1 | 5643 | 88 |
| 2 | 5643 | 85 |
| 3 | 5643 | 83 |

These are single readings with stock service open. They cannot establish
the minimum under load or authorize a later switch. Reacquire fresh board
and protection data at the actual transition. No prefill, decode or observer
overhead measurement is available from this check.

[LEASE432](lease432.py) computes conservative BOOTTIME bounds for a specific
trial. It accounts for publication, draining, forward and early reverse
transitions, model preparation and the cold return reserve. The 300 seconds
in the recovery plan cover a single return phase. They do not cap maintenance
duration. Proceed on readiness and reopen promptly after verified recovery.
Four local tests cover rounding, separation, type checks and overflow.

## OBS capture and disjoint decode intervals

The local worker now takes a single private snapshot of complete observer
lines after the OBS receipt and before yielding. Collection failure cannot
authorize another request. A partial trailing line is excluded. The code
cannot account for data the writer has yet to flush. Five local process
tests of the assembled control path covered reserve arithmetic, one writer,
writer failure, owner loss and revocation. They used simulated service
effects. Independent production recovery and the OBS transition remain
unconfirmed.

[WINDOWS436](windows436.py) combines lower bounds for disjoint decode
intervals in a single capture. It counts calendar work once and weights
the rate by measured decode duration. Missing evidence on one rank makes
the combined bound unknown. The [four-rank test](test_windows_wire436.py)
uses synthetic frames with the existing decoder and checks a completion
exactly on the excluded right edge. Neither pool credit nor simultaneous
device execution follows from this calculation.

## REPLAY439 · offline counter replay

[REPLAY439](replay439.py) parses the log once per device in each call.
[Tests](test_replay439.py) compare its results with WINDOWS436, including
a real parser fed synthetic frames. A test double initially returned five
values for a three-field resume event. Correcting that fixture left the
production decoder unchanged.

From the repository root run `python3 -m tools.experiments.gb202.decode359.bench_replay439`.
Four synthetic rank logs each contain 15 progress frames. The table shows
local median microseconds per call across ten blocks of 20 calls with
alternating execution order. Each pair of results was checked for equality.

| Disjoint intervals | WINDOWS436 | REPLAY439 |
| ---: | ---: | ---: |
| 1 | 166.89 | 154.76 |
| 2 | 297.83 | 188.40 |
| 16 | 2404.96 | 532.96 |

This measures offline CPU analysis only. It gives no estimate of GPU
throughput, accepted pool work or the effect of OBS on inference.

## INDEX440 · repeated counter lookups

[SampleIndex](index440.py) stores a validated snapshot for each card.
Binary searches preserve the extra observation needed after a counter read.
For one and two intervals replay retains the direct scan. Index construction
on two intervals initially cost more than it saved (282.27 versus 270.38 µs).

Using the synthetic four-rank fixture and alternating blocks described above,
the final replay and the reader at 342432a gave identical outputs. The table
reports median CPU microseconds per call in this comparison. Single-interval
timings varied even with the same direct counter scan.

| Intervals | 342432a | Final |
| ---: | ---: | ---: |
| 1 | 150.02 | 160.79 |
| 2 | 184.57 | 184.50 |
| 16 | 670.33 | 429.78 |

Five differential and input-validation tests passed. No live request,
GPU speed measurement or change to recovery policy was involved.

## SENDCOST441 and independent launch timing

[SENDCOST441](sendcost441.py) compares two previously validated client
deliveries. It separates time before the client starts, time to finish
sending, time from send completion to first content and the remaining time
to client exit. A slower setup can conceal a faster response and vice
versa. Six local tests verified signed differences, both time origins,
the marker boundary, input preservation and output filtering. Timing
differences alone do not identify their cause.

The local independent launcher now passes the existing completion descriptor
to a separate process and checks the owner identity and the LEASE432 bounds.
Five local tests exercised normal completion, owner exit, negative response,
an invalid deadline and a mismatched process birth. Six integration tests
with simulated services passed. These tests did not arm a production
rollback or switch the model. The real service entry remains to be connected.

## GROUPLAG452 and pauses inside a matched response

[GROUPLAG452](grouplag452.py) compares serial417 captures in the order
OBS then Q. Use Q as the reference. Include decode359, live19, isolate64
and usage237 on the Python import path. The two comparisons start at each
client's request and at its first content group respectively. They report
when each stream first reaches the same cumulative usage threshold, even if
the group sizes differ. A missing group match or incomparable pair leaves
the comparison unavailable. Invalid capture bindings are rejected.

In one synthetic pair the first content and final delivery times matched.
The middle group arrived 4 ns later under OBS across thresholds 65–136.
At 1 ns tolerance the longest run covered 72 thresholds with a summed
excess of 216 ns times thresholds. At 4 ns the run disappeared. These
values exercise the comparison only. Nine focused tests passed, including
unequal group counts. A separate check against expanded threshold times
agreed on both clocks for 1,000 generated pairs.

These are client observations of groups. They cannot establish individual
token latency, detect a record missing from both co-recorded series, or
attribute an effect to the observer without matched hardware measurements.

## Preparing the temporary gateway image

The private launcher can stage the temporary image while C stays in place.
It uses one name derived from the gateway journal directory. Exclusive file
creation protects existing files. The launcher checks the original image
before and after the write, syncs both file and directory, and passes the
observed file identity and digest to the independent process. Only the
existing first transition moves the extra image into the return slot.

Six local tests covered the move into an empty slot, the exact identity
in the serialized launch input, incorrect bytes, a changed baseline, a
pre-existing symbolic link and a missing acknowledgement after the write.
The last case left a single identifiable file and rejected a second write.
The 26 related launcher and process tests passed. These tests used local
directories, fixture ownership and simulated services. Independent return
on the target and the performance impact of OBS remain unmeasured.

## Controller preparation after gateway release

The controller child waits for the independent gateway release before
entering the operator lock. It checks the active temporary generation and
open admission, prepares the worker plan against the existing deadline,
and leaves the lock before the holder handshake. A lost release, changed
process or generation, closed admission, spent allocation, insufficient
return time, failed protection check or revocation during validation
prevents the handoff.

Nine controller tests passed with the real plan builder and temporary
journals. The 32 related tests also passed. The host, live validation
and dispatch endpoints were simulated. No live window opened. The
remaining integration must supply the actual locked host and protection
callbacks and demonstrate independent recovery before limiting access.

## Binding the temporary host to each role

The controller now has a local implementation of the operator lock and
registered pair lookup for the temporary gateway. The host becomes usable
only after its gateway PID and boot match the release. The worker checks
its permission before and after the access protection check. The recovery
role uses its own recovery checks after controller loss. The controller
and observer cannot issue worker operations through the host guard.

Ten local cases exercised the file lock, owner identity, time reserve,
board refusal, revocation during protection, a replaced gateway, a view
inherited from another PID, role separation and recovery after issuer
loss. The 41 adjacent launcher tests passed. These checks used local
temporary directories and simulated site interfaces. The resident units
still need a complete joint launch and confirmed independent return on
the target before access can be restricted.

## Coordinating the controller and worker entries

The guardian now binds the local listener and prepares the resident input
before launching the controller. The worker launch stays behind confirmation
of the temporary gateway and receipt of the prepared operation. Both holders
select their role from the actual service identity. They use the same
deadline, separate gateway and model journals and the existing TEMP binding.

Seven new isolated cases and 51 related tests passed. A lost controller
reply prevented the worker launch. Even a successful simulated supervisor
without independent gateway return evidence could not report success.
The tests supplied local stand-ins for service launch and the host.
Actual service activation, return on control loss and an OBS versus Q
hardware comparison remain outstanding.

## Target recovery and gateway handoff, 25 December

On the target host a separate guardian observed the controller exit through
its pidfd with a live recovery timer. The rehearsal stopped before access
changed. The first operational attempt stopped before notice publication.
The original gateway had accumulated nine deliveries of unknown outcome.
The earlier snapshot recorded seven. Two live observations bracketed the
owner and transport checks with no active or pending requests. All nine
outcomes remain unknown.

The next operation activated the temporary gateway but did not complete
its handoff. The isolated return process recorded issuer exit and restored
the stock gateway. The recorded interval from trigger to verified return
was 9.353 seconds. From the start of maintenance to verified reopening it
was 21.837 seconds. The original model stayed live throughout. No OBS
request was issued in that operation. The subsequent read-only transport
check detected transient queues. The original cause of the incomplete
handoff was not retained.

The next build bound the exact returned gateway generation, preserved the
previous history and allowed a bounded resample of transient TCP state.
The final checks still require socket ownership and empty delivery queues.
Unknown counts, foreign owners and changes in activation remain grounds
for refusal. This time the temporary gateway opened, the independent model
guardian armed, and both controller and worker started on the target.
These observations establish the gateway recovery path only.

## First OBS process start on TP4, 25 December

After confirmation of the model return timer, the gateway displayed the
maintenance notice and accepted work drained. The stock miner released the
four GPUs. The Q stop and OBS start each have a separate dispatch and effect.
At 02:55:33 MSK the pinned OBS container was running with zero restarts,
the pinned Q container was stopped and no compute processes were visible yet.

At 02:57:16 MSK compute processes were visible on four distinct GPUs. Free
memory was 22,278 MiB per device. Temperatures in device order were
40, 39, 36 and 36 °C. These readings describe the load phase. The service
remained in maintenance under independent recovery. A successful response,
observer phase records and a matched service comparison were still pending
at that timestamp.

## First TP4 observer delivery and interrupted return, 25 December

The observer received two callbacks in two batches. The first arrived
1,189.249 seconds after the reader started. It carried iteration details
without a usable timestamp. The second had no details. The observed gap
was 0.749 ms and maximum packet delivery time was 1.785 ms. The reader
remained in HOLD. These are callback timings. Neither phase, token
latency nor the effect on model service can be inferred from them.

The gateway recorded one additional admission, taking totals from two
admissions and two completions to three admissions, two completions and
one unknown delivery. Active and pending counts both drained to zero.
The operator had a body record and a retired slot but no verified client
exit or stream capture. The request remains spent. No repeat was issued.
A subsequent reading while OBS was running showed 9,354 MiB free on each
of the four devices.

Independent recovery detected issuer exit and obtained the writer handoff.
It did not complete the return. The old path could not account for the
unknown delivery. The same gateway generation could no longer accept a
second serial control under that notice. This is a failed recovery case
despite the previously successful early return with an unchanged model.

A separate recovery process kept the maintenance notice and mining hold,
preserved the outstanding delivery as unknown, and verified the stopped
writer and exclusive lock. A TCP queue snapshot interrupted the return
before any stop dispatch. Fresh idle observations then allowed one OBS
stop. The start accounting horizon crossed a journal boundary after the
stop. Once the stopped layout and settled accounting were confirmed,
recovery continued from that hold. The original C container was running
by 03:26:56 MSK, with OBS exited and zero restarts. At 03:30:07 four
devices showed compute processes, 22,278 MiB free each and temperatures
of 33, 32, 31 and 30 °C. Service verification was still pending.

## Verified C recovery on TP4, 25 December

The independent cold-start process confirmed readiness 626.028 seconds
after the recorded C start effect. All four devices had compute processes
with 9,530 MiB free per GPU at that point. A separate service waited for
that process to exit and checked the readiness record and exclusive
ownership. It restored the saved gateway under the existing maintenance
notice, verified a fresh generation and a protected refusal, then issued
one new authenticated control on C. The unresolved OBS delivery remains
in the original generation. No request or model launch was replayed.

| Measurement on restored C | Result |
| --- | ---: |
| Input / cached / output tokens | 371 / 0 / 192 |
| HTTP status and finish reason | 200, length |
| Visible chunks | 33 |
| First useful content after sending the body | 1,087.954 ms |
| Last content after sending the body | 1,435.993 ms |
| End of stream after sending the body | 1,503.375 ms |
| Full client time including the initial handshake | 1,790.715 ms |
| Total maintenance interval through marker removal | 44 min 3.717 s |

Client timestamps are truncated to whole microseconds. The 32 intervals
between visible chunks had a nearest-rank p95 of 19.107 ms (rank 31)
and a maximum of 28.545 ms. These describe one response. Per-chunk
token counts were unavailable, so individual token gaps are unknown.

The synthetic answer, completion accounting, profile checks and client
exit passed. The original model and gateway were active with automatic
restart restored. Unauthenticated model discovery returned 401.
Authenticated health and model discovery both returned 200. Normal mining
management resumed after reopening. The temporary rules were removed,
the operation's waiting services retired and the inactive gateway file
parked. A final check confirmed the original C identity, open admission,
hardware protections and service policy.

**Only C has a verified response.** The observer comparison remains
incomplete. The recovery required operator intervention before the
independent cold start. A future trial must handle an unknown delivery
without that intervention and preserve the single accepted response
through settlement. No simultaneous mining measurement was taken.

## Delivery and independent recovery on 25 December

One OBS control was issued. Its final disposition is still unknown. Two
frontend datagrams lack sufficient timing evidence for a comparison.
There is no verified OBS answer or measured cost of OBS on this attempt.

The original monitor required an idle engine during the only admitted
request. The isolated reproduction rejected the request's own active
generation. A second reproduction lost a queued final packet when the
protection check ran first. Both failure paths are real. The first run
did not retain the ordering needed to attribute this particular loss.

The candidate keeps the pre-send checks and immediate withdrawal. After
the one grant, [the receiver](delivery486.py) drains the accepted transfer
up to its original deadline. A failed guard is recorded separately from
the client's real exit code. The private trace records the grant, final
packet or transport failure, guard status and exit without response data.
An unhealthy guard cannot earn experimental credit. The gateway must
still drain and the engine must be idle before a switch.

[Passive counters](reader484.py) preserve the detail fields separately
when the timestamp is absent. Those counts cannot prove GPU execution
time or establish overlap. [The logger](startup488.py) disables a failed
adapter and contains ordinary exceptions without retry. A missing source
invalidates the measurement and prevents dependent experiments.

The recovery candidate binds the retired slot to its original request
and writer, verifies the closed interval, then requires an idle registry,
engine, transport and a released gateway owner. One guardian can restore
the saved service. The unknown record stays in its own generation.
The restored gateway receives a separate readiness check. The original
request cannot be sent again.

| Check | Result |
| --- | ---: |
| Six vLLM files compared with the archived r43 sources | 6 matched |
| Local final-packet ordering and missing-result cases | 7 passed |
| Integrated delivery, pre-send and isolation cases | 6 passed |
| Passive field capture tests | 11 passed |
| Adapter fault tests | 8 passed |
| Isolated recovery tests on the target while C remained open | 8 passed |

The first target bootstrap used the wrong Python isolation flags.
The next read-only check compared a gateway identity with the digest
of its entire restoration receipt. With the receipt and its nested
identity checked separately, the target loaded 88 modules, passed all
eight cases including a separate process handoff and confirmed C active
on four GPUs. No model or gateway was restarted during these checks.
Physical automatic recovery through this failure branch has yet to run.

## Recovery preparation and observer capture

The first run produced two legitimate packet shapes. The reviewed r43
frontend can omit iteration stats when it receives no output records.
The scheduler can also omit details on a zero-token step or a count-only
update. The 748,676 ns gap measures receipt spacing. The surviving data
cannot distinguish the underlying branch, establish a lost packet or
assign a phase to any rank. All four vLLM files identified in
[the compatibility review](https://github.com/Dest1k/neuro/blob/b9447ccc87ece307b98915c90f548b259b7108bd/docs/gb202-compat485-20261225.md)
match the installed sources.

The new kit installs reader484 under the name imported by the stock
capture entry and binds the fault-isolated logger. Three additional
in-memory capture tests reproduced a timed packet, both partial kinds
and a broken stream. A partial record is preserved on failure. A missing
end marker cannot attest complete coverage. See
[the capture examples](https://github.com/Dest1k/neuro/blob/476fce1ae4aafaab6c51cb01a002693e41f59882/docs/gb202-obsread494-20261225.md).

The new guardian entry fixes a local import that shadowed an interpreter
check and avoids charging quiescence a second time after the writer
yielded. The full cold recovery reserve and coverage margin remain intact.
All 10 isolated return cases passed on the target with the 88-module build.
A separate on-host exercise detected a real issuer exit before access
changed. This exercise did not switch models or test a cold return.

A parked temporary image was identified by its original manifest and
file identity and archived. Two later attempts stopped with service open
before any model command. One saw inconsistent connection counts across
the host and engine, the other failed the queue check. Each was reconciled
against the original C owner and 59 admitted, 59 completed, zero pending
and zero unresolved gateway entries. The exact transient source was
not preserved. A short existing read-only interval now covers both errors.
It still requires a complete clean observation and stable gateway counts.
All ten transient and persistent mismatch cases passed. No operation,
grant or request is retried by this change.

## Four-GPU observer result on 25 December

**Inference and delivery succeeded. The experiment is uncredited.** The
r43/1214 process group ran on four GPUs after C had stopped. One request
produced a verified HTTP 200 response with the expected content digest,
371 prompt tokens, zero cached tokens and 192 generated tokens. The final
packet and exit code 0 survived an exception in a protection check.
Gateway counters advanced from two to three admissions and completions.
Active, pending and unknown counts were all zero at reconciliation.
Neither this request nor the unresolved first OBS request was repeated.

The receiver retained the final packet despite the exception. Its trace
identifies a shared assertion helper, which hides the failing condition.
The trace wrote the exception marker after F, so its timestamp cannot
establish when the check failed. The earlier run lacks this trace. Its
precise cause remains unresolved. The isolated follow-up records the
decision site and stamps the first failure where it is observed. Nine
socket tests and six integrated checks passed. This change did not alter
the live trial.

[Recorded measurements](obs498.json) are observations from two separate
activations. The earlier C request was a recovery check with a different
admission path. These rows cannot establish the cost of the observer.

| Client measurement | OBS | Earlier C recovery |
| --- | ---: | ---: |
| Start through request body sent | 1,302.263 ms | 287.223 ms |
| Body sent to first text | 1,005.351 ms | 1,087.954 ms |
| Body sent to EOF | 1,465.280 ms | 1,503.375 ms |
| Start to first text | 2,307.615 ms | 1,375.177 ms |
| Start to client finish | 2,767.661 ms | 1,790.715 ms |
| p95 of 32 gaps between text chunks | 17.183 ms | 19.107 ms |
| Largest gap | 20.103 ms | 28.545 ms |

The 33 OBS text chunks carried one token, then 31 groups of six, then
five tokens. Chunk gaps use the nearest-rank percentile. They do not
measure individual token latency.

The saved observer file matched its live digest after shutdown. Two
slices contained **one timed prefill and 32 timed decode callbacks**
inside the request interval. One additional decode detail lacked an
iteration timestamp and one update lacked details. The second slice
expired at its tail. There was no normal end marker. These are frontend
observations for one engine. They provide no per-rank GPU timing, proof
of complete coverage or authorization for overlapping work.

After the writer yielded and the registry drained, the independent
guardian took ownership without an accepted OBS checkpoint. It stopped
OBS before starting the saved C instance. C processes were verified
on all four GPUs.

### Automatic return confirmed on 25 December

The independent recovery path delivered a correct 192-token C response
to a 371-token input. First text arrived 1,010.351 ms after the body
was sent, EOF at 1,469.068 ms. The gateway had completed all four
admissions and had no active, pending or unknown requests. Access checks
returned the expected 401, 200 and 200. Normal service reopened at
04:47 MSK after 1,969.518 seconds of maintenance. The original restart
policy and miner management were restored and all three temporary
processes exited. No manual restart or repeat of the OBS request occurred.

The return used a different verification path. Its timings cannot establish
the cost of OBS. This trial earns no joint load credit.

### Reproducing the guard refusal

The installed coordinator places a reserved request in its queue before
admission. The gateway already counts that request as active. An isolated
replay with the original guard reproduced the refusal during this interval.
The old record identifies only the shared assertion helper, so the precise
predicate that fired on hardware remains unknown. The reader also waited
for its full capture deadline to write the end marker, while the operator
could return earlier. The incomplete record stays incomplete.

### Paired run with an explicit end of capture

The temporary serial gateway now passes the slot's verified internal
request ID to the coordinator after checking the payload. During delivery
the guard accepts at most one matching queued or active request. A foreign
ID, two entries, an unknown response or lost HOLD still fails. The empty
queue requirement applies before the body and after delivery. The original
service and other request paths keep their existing ID generation.

Only after validated delivery and drain, the writer asks its bound reader
child to finish once. The request uses a process descriptor with parent,
namespace, start time, signal handler and file identity checks. An absent
reply or missing end marker invalidates the measurement. Neither can delay
the independent return indefinitely. The new reader retains the first receipt,
the expiry of the last indexed observation and the iteration range of each
slice. This lets the offline check distinguish stale data during delivery
from silence after EOF. A terminal update without details cannot extend
the lifetime of an indexed observation.

The fresh package passed ten isolated return tests on the host. A separate
loss of the issuer was detected before restriction. No model request was
made during that test. The pilot uses the existing quality359 criteria
for the two matched serial legs. The order is OBS followed by the restored
C. Report both the full client interval and the interval from body sent,
which excludes control admission time. Record delivery, eligibility of
the trace and the quality screen separately. No partial work is permitted
on incomplete evidence or a failed screen.

### Closed TP4 observer recording on 25 December

The next run delivered the correct 192-token response to the 371-token
control with zero cached or reasoning tokens. The serial checkpoint was
accepted. The original delivery fault did not recur. OBS had compute
processes on four distinct GPUs. The first timed prefill was followed by
32 timed decode callbacks. The final decode detail without a timestamp
and an empty update were both after the last visible text. They provide
no additional timed iterations.

The reader completed a 1,319-byte record with the normal end marker,
no trailing fragment and no index gap from 0 through 33. At client EOF
the conservative residual lifetime of the observations was 288.249 ms.
The client received 33 nonempty text groups. First text arrived 1,187.576 ms
after the body was sent, EOF at 1,601.243 ms. The p95 and longest group
gaps were 21.097 and 21.999 ms. Including admission, first text took
2,572.314 ms and the client finished in 2,986.115 ms.

[Relative timings and counts](obs506.json) describe the observer leg only.
The return log shows the observer stopped before the original C started.
The run did not include mining. Per-GPU overlap cannot be inferred from
engine callbacks or the list of GPU processes.

### Matched result and service recovery

Both serial controls used the same temporary gateway, input profile,
content digest, 371 prompt tokens, zero cached tokens and 192 generated
tokens. The original C ran second. Both clients finished with valid
HTTP 200 responses and 33 useful text groups. The observer log closed
successfully. **The service quality pilot failed.** The next overlapping
workload stays on HOLD. [Paired delivery times](pair506.json) are
relative to each client's own send event.

| Metric | C | OBS |
| --- | ---: | ---: |
| Client start to first useful text | 2,212.683 ms | 2,572.314 ms |
| Client start to finish | 2,540.067 ms | 2,986.115 ms |
| Body sent to first text | 902.556 ms | 1,187.576 ms |
| Body sent to EOF | 1,229.837 ms | 1,601.243 ms |
| First to last useful text | 322.759 ms | 343.122 ms |
| p95 gap across 32 adjacent groups | 14.571 ms | 21.097 ms |
| Longest gap | 29.463 ms | 21.999 ms |
| Delivered tokens per second over the full client interval | 75.589 | 64.298 |
| Delivered tokens per second from body sent to EOF | 156.118 | 119.907 |

The existing 5% latency and 97% rate screens failed on both timing
boundaries. OBS took 446.048 ms longer end to end. The largest difference
was 284.772 ms from response headers to first text. The interval between
first and last text accounted for 20.363 ms. Admission accounted for
74.611 ms and last text to EOF for 66.024 ms. This one ordered pair
cannot isolate logger overhead from startup, process scheduling and
transport variability. Group intervals do not establish token ITL.

C resumed on all four devices after OBS exited. Both replies and the
C service policy were confirmed before reopening stalled. The model
guardian was waiting for its gateway child to exit. The child was
waiting for a completion signal or the independent timer. The original
exception location was still unavailable before the join. A separate
read-only verification caught a nonempty TCP queue. It issued no release.
The later verification required complete idle observations, both engine
gauges, unchanged ownership, actual hardware protections and a drained
registry. The operator then finished the remaining release once. No
request, commit or model switch was repeated.

The main notice lasted 2,471.974 seconds. At 05:39 MSK normal access
and miner management were restored. Fresh checks confirmed the expected
401, 200 and 200 responses, automatic restart policy and no unknown
requests. The temporary gateway was still serving at verification.
The original image was preserved for the existing resident to restore.
The end-to-end return therefore required operator intervention.

A local correction for the next run verifies an already committed C
without promoting it twice. It bounds re-observation of transient TCP
states, preserves all release checks and distinguishes the one unhold
acknowledgement from asynchronous miner startup. Ten focused cases
and ten existing recovery cases passed locally. This correction was
not installed into the active operation.

### COMPARE513 · Delivery within the matched pair

The independent replay of [pair506](pair506.json) reproduced the
446.048 ms client difference. Of that, 359.631 ms (80.6%) elapsed before
the first useful text. From the end of the request body to first text
the difference was 285.020 ms. These intervals overlap.

| Visible group interval | C (ms) | OBS (ms) | OBS minus C (ms) |
| --- | ---: | ---: | ---: |
| First gap | 29.463 | 21.999 | −7.463 |
| Second gap | 14.571 | 21.097 | +6.526 |
| First two together | 44.033 | 43.097 | −0.937 |
| Remaining 30 together | 278.726 | 300.025 | +21.300 |
| All 32 together | 322.759 | 343.122 | +20.363 |

Both maximum gaps occurred first. The second gap set the nearest-rank
p95 in both streams. The two early gaps together were shorter on OBS,
even though its p95 was higher. The first group already delivered one
token. The remaining 191 tokens over all 32 gaps give 591.773 tokens/s
for C and 556.653 for OBS. This diagnostic rate describes grouped client
delivery. The full quality screen retains all 192 tokens and every pause.
It still fails. One pair cannot establish a cause or individual token times.
The [regression test](test_quality359.py) uses the recorded group boundaries.

### RETURNEDGE512 and the observed return sequence

The saved resident state showed an issuer exit at the first wait. The
second wait still held the completion event and the original deadline.
The event counter was zero. The model guardian was waiting to join the
resident. The original source line of the failure before release is
unknown. An early completion signal is a separate reproducible case.

The [independent correction](https://github.com/Dest1k/neuro/commit/77c3bae75d3d995eecd26d57783fa968dd463068)
passed its five isolated checks. It adds a directory watch to the second
wait. The integrated candidate also reads the terminal record before
acting on it. A writer can create an empty file before finishing its
contents. The completion signal only wakes the reader. A complete outcome,
the original recovery binding, exclusive ownership and the existing
service checks remain necessary. On failure the guardian records the
module and line of the first known decision site before joining the child.
It omits paths, exception text and requests.

The local candidate passed 11 notification and error checks plus 20
promotion and recovery checks. A late opening record woke the resident
with no completion signal. A partial write waited for close. Missing or
conflicting outcomes, a changed recovery binding and a spent return
intent all failed closed. The running operation kept its original code
and timer. These results cover the local candidate only.

### ALIGN515 · Frontend timing in the OBS leg

The two brackets for monotonic time minus boot time overlapped. To
retain the outer uncertainty, the replay used the combined limits of
−773 to +2,027 ns. The prefill callback preceded first visible text by
3.318539–3.321339 ms. The final timed decode callback preceded the last
visible text by 1.889755–1.892555 ms. The untimed detail arrived after
the last text. From the client completion marker to EOF, 70.014142 ms
elapsed. These observations locate callback and delivery boundaries.
They cannot attribute delay to the observer, identify individual tokens
or establish GPU overlap.

### REOPEN517 and demand before miner startup

The [five isolated checks](https://github.com/Dest1k/neuro/commit/fd4e03de3dfd6169c41a995bdd409b8071e59a58)
passed against the proposed recovery code. They cover a brief pause,
missing acknowledgement, a miner error, a foreign HOLD and an owner
change. The candidate waits up to 30 seconds for the stock miner after
acknowledgement. The earlier hardware build sampled it immediately.

A [separate simulation](test_demand517.py) places a new request before
the asynchronous miner start. Both cases have 120 seconds left and
assume an immediate start when demand ends. Five seconds of demand
allow both final checks to pass. With 35 seconds of demand, all 60
observations from 0 to 29.5 seconds are negative. The method reports
an unresolved release at 30 seconds. Access is already open and the
single unhold command was acknowledged. The caller cannot record
`opened` yet. Neither condition justifies repeating the command.

The coordinator can defer startup while a request is queued or active.
Freezing an [existing process](../../../../docs/gb202-live19-accept31-20261221.md)
can leave it running in the coordinator's view. The simulation tests
deferred startup. It supplies no cause for the earlier hardware failure.

For the isolated test, set `NEURO_REOPEN517_SOURCE` to the reviewed
candidate directory and `NEURO_REOPEN517_FIXTURE` to the original
REOPEN517 test file from the linked commit. Without those inputs
the case is skipped.

### DEMAND518 and the final recovery checks

The [eight demand tests](https://github.com/Dest1k/neuro/commit/a2ff5aa61e68a7d8190644c06b23234e16bab674)
passed on the isolated patch. Four of seven [additional tests](test_wait519.py)
failed. A single busy sample could use the whole remaining window.
Continuous demand consumed the completion reserve. A healthy sample
could succeed after an owner change or after its observation limit.

Candidate 519 keeps the original unhold operation. A queued or active
request refreshes the 30-second start allowance through the latest
observation of demand. Waiting stops before the existing completion
reserve. The return path checks the owner and clock on the successful
sample and again after the final stock check. This leaves time for
completion without guaranteeing the latency of a blocking service call.

| Simulated case | Observed outcome on candidate 519 |
|---|---|
| 35 s of demand followed by 10 s idle | Both stock checks passed and the caller recorded `opened` at 45 s |
| 1 s of demand, start still absent | Wait ended at 30.5 s without `opened` |
| Continuous demand, 120 s total with 15 s reserved | Wait ended at 105 s without `opened` |
| Owner changed or budget expired during the final check | No `opened` |

The five complete return cases each issued one simulated unhold call.
All eight original, seven additional, five return and 31 earlier recovery
checks passed on local fixtures. To run the seven extra checks set
`NEURO_STOCK_SOURCE` to the isolated stock module. They skip when it is
absent. No experiment or deployment occurred in this verification.
These cases cannot establish the cause of the earlier hardware incident.

### L506 gateway return and candidate 520

The model and gateway have separate outcomes. The saved four-GPU
inference service was running on its normal restart policy. The observer
had exited. The temporary gateway was still serving requests. Its original
image was present and verified. The operation slot remains occupied.

The gateway resident entered its return phase after the original issuer
exited. The maintenance interval ran from 07:41:01 to 07:46:01 Moscow
time on 25 December. The resident confirmed a closed gateway, zero active
and pending entries and idle engine metrics. The next transport check
failed before the final delivery check, route seal, return intent or image
exchange. The guardian then reported the resident's nonzero exit at join.
This does not identify any earlier exception in the model guardian.

One assertion grouped the engine listener count, direct connection
balance and bridge connection balance. The saved stack identifies the
assertion. It contains no counters to distinguish those three conditions.
A transient mismatch is plausible. The evidence cannot prove it.

At 08:04 the temporary gateway returned 401 for unauthenticated model
discovery and 200 for both authenticated health and model discovery.
Its registry reported 69 admitted, 69 completed and zero active, pending
or unknown. The coordinator was ready and both holds were clear.
The expired marker and both operation tables remained. The three timed
address sets had no live targets. These observations establish availability
through the temporary gateway. The return-effect record is absent.

The local fallback scheduled for 07:39 started at 08:03:02. The receipt
was reconciled with the active turn. The cause of the delay is unknown.
The resident had its own independent schedule.

Candidate 520 reports distinct failures for the listener, direct balance,
bridge balance and combined imbalance. Only the balance errors allow a
fresh read of the transport snapshot under the same coverage. There are
at most four reads, 25 ms apart, with a 250 ms budget to start a new
read. The checks of engine activity, ownership and delivery stay mandatory.
A persistent mismatch stops the return. The change issues no extra
notice, model request, exchange, restart or release.

All eight [isolated checks](test_idle520.py) and 36 prior recovery checks
passed on the assembled candidate. The tests use simulated socket rows.
Set `NEURO_RETURN520_FIXTURE` to the isolated candidate loader to run the
eight checks. They skip without that fixture. The candidate has not been
deployed. No new switch or reopening was issued during this review.

### Offline validation of expired address sets

The [EXPIRED521 tests](https://github.com/Dest1k/neuro/commit/881c2fccfd6da06cf294f7488ebd6ada5ba415d5)
passed on their original fixture. A separate replay found that an empty
set could pass with an inconsistent timing record. The example allowed
100 nanoseconds from application to the deadline for a 50 millisecond
timeout. The original route requires the entire timeout to fit strictly
before the deadline. The example also used an interface name as an IPv4
target.

The local validator now checks integer clock samples and converts the
timeout to nanoseconds before comparing it with the remaining interval.
Equality at the application deadline fails. Reading a consistent expired
record at or after the deadline is allowed. All three expected targets
must be IPv4 addresses. The original seven cases passed with corrected
inputs, as did six [additional tests](test_expiry522.py). The corrected
fixture uses a documentation address.

The extra tests require the original isolated inputs in
`NEURO_EXPIRED521_SOURCE`, the published test file in
`NEURO_EXPIRED521_FIXTURE`, and the reviewed validator directory in
`NEURO_EXPIRY522_SOURCE`. Without them the tests skip. Only synthetic
records were checked. No live rule was inspected, changed or removed in
this verification. The results do not certify gateway recovery.
