# R43LIVE359 · recovery after stopping C on the same boot

24 December 2026. **No live switch or overlap measurement here.** The
[gateway recovery check](../upgrade241/restore.py) expects the original
workers and stock process. The [boot recovery path](../../../../docs/gb202-local13-return5-20261221.md)
requires a boot change. Neither establishes that independent recovery
can restart the saved C after a switch on the running host.

## SERVICE371 · local service manager, 24 December

In an isolated user service with automatic restart disabled, the controller
exited and the test handler rejected its own deferred action after revocation.
One stop job remained active after the leader exited, with three, then two,
then one child left in its control group. Five process handles eventually
reported exit. The unit became inactive and both job list and group emptied.
The first two fixture starts failed before connecting. The second logged
an invalid alarm call. Each failed instance was checked for cleanup separately.

The 21 stored files and the final observations were verified offline.
Leader exit alone cannot establish release. The fixture did not exercise
the live manager, automatic restart, GPU contexts or an actual C restore.
The saved handler can release its lock while waiting and proceed without
a generation check. Its saved backend treats a failed container read as
stopped. Bind the actual versions, recheck revocation after waiting and
keep unreadable state unknown before deciding whether recovery can proceed.

## BIND373 · saved handler and rollback

The isolated comparison of the saved handler and its proposed change
reproduced all 33 scenarios, with 29 changed outcomes. A start waiting on
the miner ran once after revocation in the original code and zero times in
the modified copy. A failed container inspection now left the request held
and state unknown. The reverse patch restored all eight input hashes.
The dispatcher and locks were real. The external service, power, container
and miner responses were fixtures.

The delayed-request tests covered start and preparation. The ordinary stop
call still lacks the same instance check. An old operation targeting a prior
candidate could reach the restored C after activation changes. This risk
requires a separate check at the command consumer. Preserve unconditional
emergency stop. No deployment, current site binding or recovery of the live
model was established by this test.

## RETURN375 · a delayed command across an activation change

On saved code the extra BIND373 case delivered both old ordinary commands
to a simulated replacement through new connections. The isolated change
bound command consumption to the intended activation and rejected those
commands. All 39 local checks passed, including unconditional emergency
stop and loss of the test controller. The reverse patches restored the
hashes of all twelve input files. External services and hardware were
simulated. The revised contract also requires updating the normal caller.

The operator made one read-only observation. It stopped before service and
container inspection because a combined comparison with a prior registry
sample failed. The evidence cannot distinguish timestamp order, revision
change and a changed unknown count. There was no retry. That sample cannot
establish a service outage, current activation or a working rollback.
Record each predicate separately against an independent baseline.

## REGISTRY377 · 24 December, 18:03:47–50 MSK

Sol's separate read-only observation found three increasing sample times
in the same gateway generation, revision 46. All three samples balanced.
Of 2,129 accepted requests, 2,124 had completed, one was active, none was
pending and four had unknown outcomes. The 34 refusals are separate.
Relative to CALENDAR351, accepted rose by 668, completed by 666, active
by one and unknown by one. These counters cannot identify the cause of
the fourth unknown, prove lost delivery or identify which check failed
earlier in RETURN375. Keep the prior reference for comparison.

Two matching observations bound activation 57 of C to the same manager,
container and image. Eight source digests do not establish loaded code,
rank placement, memory headroom or rollback readiness. All 34 offline
checks passed. The next check must reconcile the engine, direct paths
and outstanding delivery against one fresh registry observation before
relying on a drain. No switch or access restriction occurred here.

## RECONCILE379 · 24 December, 18:21:03–06 MSK

The operator made one observation with service open. Against REGISTRY377,
both accepted and completed increased by 102. Both boundary samples had
2,231 accepted, 2,226 completed, one active, zero pending and four unknown.
The engine had one running and none waiting. Matching counts do not identify
the same request. Empty transport queues cannot prove past delivery. The
direct path check returned unmatched, so isolation remains unconfirmed.
The observation produced no grant. No live barrier or switch ran.

The 16-file manifest and the operator's 38 isolated cases checked out.
Those cases start at the join and the successful fixture uses two historical
unknowns. [Replaying the preceding check](test_reconcile379.py) reveals a
separate issue. Applied to the archived A54 inputs, the proposed strict
open check rejects four unknowns against three before reaching the join.
Public continuity validation accepts the numerical increase. That result
alone cannot certify a drain.

Keep the old record unchanged. Compare with the independently observed
history, then require a fresh uninterrupted check of the actual engine,
public path and direct paths within the operation. In a synthetic later
interval, completion alone still failed with unverified direct paths.
Only the fixture with all checks clear could establish a current quiet
sample. The four historical outcomes remained unknown. A fifth unknown
inside the interval invalidated the check. Never copy a reconciliation
key from these archives into another operation. The caller transition
remains to be integrated and tested before any live use.

## RESTORE381 · recovery after the trial has started

The operator verified a single restoration of a saved stand-in on the
same boot using four local user service units. After controller exit, the
end record appeared with three workers still alive. Recovery waited for
worker exit, stop completion and group release. The restored instance
acquired a fresh owner. Seven stale commands were rejected. Cleanup found
no remaining units, jobs, groups or runtime directory. The 18-file manifest
and offline verification matched, including 32 negative checks.

The manager and CPU processes were real. The inventory, miner and model
readiness were simulated. The handler ran in process with automatic restart
disabled. The 1.302 seconds observed on the fixture cannot size a DeepSeek
recovery reserve. No production service was switched.

The fixture began with C already stopped. It saved the armed record after
the candidate had acquired its role. This leaves an earlier interval to
cover. Persist the operation and arm independent recovery while C is still
active, before any restriction or switch. Test loss during stop, between
role changes and before candidate readiness. Include controller stalls,
queued commands and automatic restart under the same ownership checks.
Do not infer site rollback readiness from the successful late-loss case.

## What the warm controls cover

Both [PAIR249 schedules](../window238/pair249.py) leave 214 s from alarm to
operation expiry. With the [timer allowance](../window238/timing.py) of
1.25 s, 212.75 s remain. The scheduled release stage is earlier, at
alarm + 44 s. A late alarm leaves 42.75 s until that stage, including
guard time. Only 30 s are explicitly budgeted for rollback.

The [18 December comparison](../../../../docs/inference-pair-64k-20261218.md)
reported 1,221.7 s to engine initialization and 1,226.0 s in the startup
summary for r43/1214 with the indexer set to 256 MiB. These timings overlap.
That startup alone exceeds the entire late-alarm remainder by 1,013.25 s.
The summary lacks a separate API-ready timestamp. This counterexample rules
out reusing the warm schedule for that case. It supplies no upper bound for
a future start. Increasing forward load or compilation time shifts alarm
and expiry equally and leaves recovery time unchanged.

## Independent recovery budget

[Offline calculation](reserve367.py) takes explicit upper bounds in ns for
revoking the candidate's ability to start, clearing partial work and freeing
resources, starting saved C through API readiness, verifying a control reply,
and a margin for uncertainty. Use the worst reachable state, including
loss of control mid-switch. Count overlapping load and compile spans once.
The calculation rounds the sum up to seconds and preserves any larger
existing rollback allocation. Stock recovery and final verification keep
their separate budgets. The synthetic values in the tests are fixtures only.

Before any service restriction Sol must verify an independent recovery
process tied to the exact operation, generation and saved C. Demonstrate
that a delayed candidate cannot take over, a start in progress is recognized,
and an unknown outcome never triggers a duplicate start. Keep access isolated
on failed recovery. Expiry of the ordinary [gateway marker](../window238/gateway.py)
alone cannot enforce that condition. Verify protections, the actual model
response, access controls and normal miner management. Reopen as soon as
readiness is established. The calculation issues no operation and changes
no timer. The independent handler and actual readiness times still require
operator evidence.

Run `python3 -IB tools/experiments/gb202/decode359/test_reserve367.py` from the repository root.

## Operator fixture review

The independent replay passed all 26 tests of the isolated SQLite fixture
(`sameboot367.py` SHA-256
`ffb20b36d6ea0d4aa010e2eb9f081155bde32c50f3210e2304d521ead4066d69`).
When the candidate starts first, loss of the controller followed by recovery
returns `blocked` with the experimental instance still present and access
isolated. This is the expected result of `test_primary_already_won`.
It prevents a second start but leaves recovery incomplete. Before a live
switch, the independent operator path must also handle this ordering.
Identify the exact candidate, reconcile pending dispatches, stop only that
instance, and verify release before restoring C. Preserve prior intent on
an unknown stop outcome. A local transaction cannot cancel a queued service
operation. The fixture did not exercise the site or consume an operation.

## TAKEOVER369 follow-up

The operator's second isolated fixture passed all 28 tests on replay
(`takeover369.py` SHA-256
`fe68aac58d2c847e94366aa95f1a5728456a4e5a9c8cc3eb1707125304bbe63b`).
The simulated dispatcher can now reconcile a complete candidate after a
controller failure. An additional six cases retained the first one, two or
three process and context entries in each of the starting and stopping
phases before the fence. All six remained isolated and blocked. The model
expects a complete inventory until its single exit event. A real manager
needs to recognize a partially started or exiting process tree, exclude
late jobs and independently establish complete release. The service and
GPU behavior on the site remain unverified.
