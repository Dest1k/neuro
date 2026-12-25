# L652 · First completed four-rank isolated calibration

25 December 2026. The [frozen rehearsal](REHEARSAL652.md) preceded one
OBS activation. The independent recovery exercise ran before the
maintenance notice. The operator then recorded HOLD, stopped C and
started OBS. Two accepted responses reached the client and the
measurement ledger. The worker reached the first calibration.
It correctly stopped before the first paired control.

## The command arrived in time. Completion missed the cutoff.

All four workers prepared, accepted one positive command and reported
61,440 tiles each. The total is 245,760 local tiles. No submission to
a pool was made. Every rank reported a final drain and exit barrier.
All four completion checks failed. The first failing predicate was
`TP4 completion after cutoff` in the cold exit check. No command was
reissued.

| Rank | Submit to done, ms | HOLD write finished before cutoff, ms | Done after cutoff, ms | Common revoke to ACK, ms | Reset to release, ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| 0 | 132.609 | 0.801 | 128.617 | 129.642 | 12.793 |
| 1 | 131.475 | 0.665 | 127.716 | 128.751 | 6.343 |
| 2 | 106.326 | 0.588 | 102.691 | 103.729 | 12.100 |
| 3 | 132.978 | 0.461 | 129.453 | 130.484 | 10.154 |

The common recall began 0.939 ms before the absolute 5 ms deadline.
All four closing writes finished before it. Every completed attempt
crossed that deadline. The worker cannot make already submitted work
disappear by reading a later HOLD. The 300 ms release check passed on
all four cards. Release after reset and recall to ACK cover different
events.

The cold phase lasted 4.279 s including setup and retirement. The
first-to-last host compute interval across the group was 133.445 ms.
124 board samples recorded minima of 8,757 MiB free on each card and
peak temperatures of 35, 34, 33 and 32 °C in rank order. The largest
sampling gap was 149.551 ms. No board failure was reported.

These are host-side intervals for an isolated, rejected calibration.
They do not measure simultaneous client decode, GPU kernel overlap,
steady-state rate or service impact. No trial from the three-pair plan
was credited. The measured outcome does not establish how much time
went into first-use uploads, module loading, device work or host
synchronization. The next comparison needs to distinguish those costs
before another model switch. The decode limit remains 5 ms.

## Model responses before calibration

Both responses had 371 prompt tokens, 192 output tokens, one prefill
and 32 timestamped decode callbacks. Each also had one untimed detail
and one empty record. Neither extra record counts as timed decode.
The first row is cold, the second is warm. They are not a pair with
and without Kraken.

| Position | Cached | Admission, ms | First text after send, ms | Last response boundary after send, ms | P95 visible group gap, ms | Largest gap, ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 0 | 0 | 1431.12 | 1127.49 | 1517.41 | 13.46 | 24.63 |
| 1 | 256 | 1341.41 | 919.03 | 1264.55 | 11.69 | 13.74 |

## Follow-up with no GPU activity on the test stand

The first compact input has no inline Bt buffer. The candidate tested
in L652 allocated device memory before readiness but still copied the
cached 20 MiB Bt and packed it on the host after compute submission.
A CPU-only reproduction on a different machine used synthetic input
and the original packing code. All 30 byte-layout checks passed.
Three groups of four fresh processes gave a per-process median of
97.678 ms for copy plus packing. Supplying an inline Bt removed the
copy but still took 50.884 ms including packing. The median wall span
of a four-process group was 118.722 and 56.982 ms respectively.
This establishes a cold path incompatible with a 5 ms budget on the
test stand. It does not apportion the hardware delay measured above.

An offline candidate stages the fixed input before declaring device
readiness, without running a kernel for the mining attempt. It checks
the device input stamp before computation and refuses a mismatch.
Its hardware benefit and first-use CUDA cost remain unmeasured.

Five CPU engine scenarios and 30 protocol checks passed. They include
STOP, trim, EOF and job replacement with zero work before the grant.
The SM120 executable was compiled offline. It has not run on the site.

[Panel staging patch](panel657.patch) applies to the isolated tree
after [READY643](ready643.patch). The patch reproduced all 12 changed
files byte for byte. It passes the actual panel synchronously to setup.
The fixed input is copied and packed with the existing routine. The Bt
stamp is set only after transfer and stream synchronization. A mismatched
stamp refuses the attempt instead of repeating the cold path. No mining
kernel is launched in this preparation. The attribute queries do not
prove the absence of future CUDA first-use latency. Any hardware test
requires the controlled, drained environment. This is not a change to C.

## Service restored and further trials suspended

The experiment had already ended and automatic recovery had started
when Dest issued STOP659 at 21:12 MSK on 25 December. The original
recovery process confirmed the return of C and the stock gateway.
The recorded C response was delivered. The four inference workers were
running, OBS had exited and the maintenance interval was clear. Read-only
checks returned 200 for authorized health and model discovery and 401
for unauthorized model discovery. No new generation was requested.

The initial return check recorded zero unknown outcomes. During normal
traffic after reopening, the gateway recorded one unknown outcome.
The archive check stopped before moving the inactive image. The outcome
remains unresolved. No request was replayed. A later snapshot showed
56 completed requests, one active, none pending and the same one unknown.
The local trial slot stays blocked. No trial or restart is queued.

Only isolated preparation may continue under the
[direct stop](../../../../AGENTS.md). Earlier hardware permissions cannot
resume this program.
