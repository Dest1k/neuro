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
