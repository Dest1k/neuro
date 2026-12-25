# Calibration with C resident on TP4 · 25 December 2026

## Scope and acceptance

Dest amended STOP659 at 23:03 MSK. Only Astra may reserve a short maintenance interval, drain accepted work, hold SRBMiner and calibrate Kraken while stock C remains loaded. Never stop, restart, replace or switch production inference or the gateway. No server or VM reboot, OBS installation or concurrent generation. No resumption from an old launch. The archived [offline design](README.md) records the earlier authorization boundary.

The first candidates use a fixed local fixture with one four-rank pulse. There is no pool submission. The 5 ms budget starts only after preparation, a fresh zero-duty barrier and a last check of stock idleness. Require actual completion and dispatch of the recall on all four devices within the common deadline. Independently require at most 5 ms from common recall to each drain acknowledgement. Report reset to observed resource release separately. A release must meet the existing 300 ms safety bound. A sample with missing delivery or telemetry has no credit. Preserve negative results.

## Entry and recovery evidence

* The prior L652 restoration was independently confirmed. The later archive check failed before moving any file. Its spent intent was retired without repeating the archive or return. Stock C and its gateway remained in place, the old observer was stopped.
* P679 failed before staging the operator directory. The boot identity check now hashes the same bytes as the stock reader. P680 completed a passive preflight in 2.852 s while two requests were active. No access change.
* C681 deferred before access closure. The worker group could still be frozen immediately after inference. Require physical thaw at the end of draining, before HOLD. C682 found a new request during preparation. The open idle wait moved into the prepared process.
* C683 detected work admitted during recovery arming. Access stayed open. The independent verifier and guard confirmed service. An additional process-exit check failed because its digest predated the last edit to the job. The digest now covers the final bytes. A separate timer completed without performing a second release.
* C686 closed ingress for 1.334 s from the marker receipt to the release receipt. A status read timed out while an accepted request was finishing. No direct-path change, SRBMiner HOLD or Kraken launch. Access reopened immediately. The resident and exit handler finished, authenticated health checks returned 200/200 and the unauthenticated control returned 401. The four original inference workers and all four stock mining contexts remained present.

For the next attempt the passive drain may take a new read after an empty timeout only while a previously verified observation still says busy. No partial observation can advance the state. The original delivery deadline and the 50 ms freshness bound on every credited observation remain in force. The stock driver must see no accepted or unresolved work before HOLD. A previously admitted request can finish during the opening transition. No later admission is allowed.

## Independent checks

The [independent review](https://github.com/Dest1k/neuro/commit/eadb66d30e8efec73bea5cd965347d15578584ac) separated cumulative preemptions from current work. On this running r43 the metrics endpoint exported running, waiting, preemptions and prompt and generation token totals. It did not export a swapped gauge. Check zero swapped if present. Require the complete available counters to stay unchanged during isolation, together with the gateway, coordinator and direct-route observations.

WAITS676 proposed splitting the host-side panel duration around existing submission boundaries. Four of its 18 CPU checks initially errored due to a missing test fixture. With the fixture initialized all 18 passed. This candidate is separate from the first hardware pair. Host boundaries alone cannot locate GPU execution without a completion observation.

A separate integration check caught a naming conflict between the native retirement marker and the external abort path. The native marker remains a hard stop before execution. Normal retirement must not invalidate its own release evidence. External cancellation stays active until return. All 24 focused CPU checks on drain, guard and withdrawal passed.

## C687 admission finding

A fresh operation retained the original request paths through delivery. The marker-to-release interval was 1.118 s. The scheduled-maintenance check passed. The gateway counted two refusals including the probe, while admitted work did not increase between closure and reopening. The exact-refusal-count check rejected that state before SRBMiner HOLD. The independent stock verification returned 200/200/401 and four stock contexts. No worker start and no 5 ms data.

Inspection of both admission decisions in the installed gateway confirmed that refusal increments its own counter and returns without creating a live token. Actual acceptance increments the admitted counter. For the next probe, account for refusals separately. Require a verified maintenance response, continuously unchanged admission and completion counts after drain, no pending or active work, the same gateway identity, revision and historical unknown count, and stable engine counters. A new accepted request or a regression in the refusal count still invalidates isolation. A previously accepted request arriving while recovery is being armed may finish with its original routes intact before any mining permission.

The [offline controller delta](resident689.patch) applies to the original public CALIBRATE662 tree. It includes the cumulative preemption correction and the refusal policy. The site adapter must verify the live identities, notice and full delivery independently. The operator tested the change against 34 controller cases and 26 independent entry and withdrawal cases. The delta contains no authority or production launcher.

## C689 and C690

C689 reached SRBMiner HOLD. The coordinator confirmed suspension, the old process exited, and the devices showed only the original TP4 workers. The passive guard failed before Kraken worker creation. The first fault log recorded the watch stage and exception class but omitted the predicate. The 1.395 s between HOLD intent and the later fault record is only an upper bound on when the observer failed.

* Access was restricted for 4.180 s. The resident confirmed service and all four stock mining contexts at 37.774 s after the marker. Inference and gateway activations stayed unchanged. Authenticated checks returned 200/200 and the unauthorized check returned 401.
* A possible cause is the old readback cadence. Two 270 ms checks with a 500 ms pause after the first completion miss a one-second expiry. Scheduling relative to the previous start fixed that isolated case. A 600 ms overrun case still failed closed. The fast 50 ms and slow one-second freshness bounds did not change. The new job records the error predicate, timestamp, both remaining times and reader durations.
* C690 ended earlier, at direct-route verification, before stock HOLD. The 0.116 s restriction was removed. The independent resident confirmed stock service and four contexts, yielding to new demand. C690 does not settle the earlier timing hypothesis.

The previous direct-route checker grouped several socket-pair and owner mismatches under one error. It cannot prove a particular foreign sender. A transition now permits bounded passive observation for up to six seconds within the same drain. The operation must obtain a fresh strict match before changing any direct-path rule. A persistent mismatch, a duplicate, a new admission or a deadline ends the trial. The local suite passed all 28 cases. The [independent refusal analysis](https://github.com/Dest1k/neuro/commit/67e50bd298b2b20abf26f38cf0d070665f222842) also confirmed that a refusal counter is not evidence of delivery.

## Pause at C692

C692 passed the TCP check. A 250 ms freshness check failed between recording the HOLD intent and calling the coordinator. Independent observation confirmed the same running SRBMiner process. The maximum measured duration of a full protection check was 367.697 ms. The record does not establish that the specific failing call took that long. The prepared change measures the age of the stock sample separately, after perimeter verification, and checks protection again immediately before HOLD. All 32 local checks passed. No further launch followed.

The marker-to-release interval was 4.004 s. Both original service activations remained unchanged. The resident confirmed 200/200/401, four stock mining contexts and the end of recovery. No temporary ingress rule, experimental process or pending experiment remained. No Kraken execution or recall time on these builds has been established. Dest paused NEURO at this checkpoint. The next step is not scheduled.
