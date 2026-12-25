# READY643 and the TP4 rehearsal before L652

25 December 2026. [L629](JOINT629.md) ended before any joint work.
The original C service and its gateway returned. The post-return
registry was clean at closure. Subsequent normal service recorded one
unknown delivery. We retained that outcome without resubmitting it.
All later observations of that activation must preserve its count.
Draining still requires zero pending and zero active requests.

## What failed in preparation

- A delayed preparation variant reached its local ready point at 550 ms
  but the publisher rejected the original expired warm chain. An
  additional counterexample admitted after a gap. The variant passed
  five of six CPU cases and was excluded. READY643 requires a fresh
  acknowledgement after device preparation. Its seven targeted checks
  passed. The earlier expiry cannot be used to authorize computation.
- A partial fanout on a CPU fixture produced three positive writes and
  hit the cutoff before rank four. A separate cold run failed the rank
  check. Neither was credited. The monitor could also consume the
  first completion during publication. Publication and receipt scanning
  now share one reentrant lock. External stop is signalled before lock
  acquisition. Per-write safety, the 5 ms absolute limit, independent
  watchdogs and the 1 ms recall reserve remain. Diagnostic records
  distinguish rank, command, admission, completion, recall and release.
  Scheduling jitter can still reject a real attempt.
- The [independent review](https://github.com/Dest1k/neuro/blob/db794b64789b71e73d8a841724c564eabd4b5c77/docs/gb202-chain642-20261225.md)
  identified two counterexamples in components. The integrated sink
  replaces zero placeholders with first and last text bounds before the
  probe. The selected binary has no context-release callback during the
  pulse. Tests reproduced the general callback case and measured zero
  calls in the selected mode. Shutdown still joins the worker and
  confirms reset and process exit. The private peer serves one fixed
  job with no rollover. Each trial consumes its own process generation.

## Evidence with C still serving

The installed but unstarted workload package and the frozen test and
live transports use the same native source and 107 matching modules.
The CUDA executable SHA-256 is
`7d822e00283b2b7de06ec2ddccf26319aa2499052c3e841fe6f358d1aa153e9f`.

| Exercise | Result |
| --- | --- |
| 22 L611 and 2 L629 traces × two clock bounds × three positions | 132 simulated four-rank grants and recalls. All 12 cold cases withheld. All 144 deliveries confirmed in simulation. |
| 17 injected faults | No credit, including incomplete fanout. Delivery completed. |
| 6 end-to-end CPU cases | Stable simulation, historical negative, local zero, ingress, missing telemetry and unknown delivery all followed the expected branch. |
| 10 stop and concurrency checks | Included transient markers, directory replacement, backlog, external stop between writes and expiry. |
| P651 on the serving host | Independent recovery handled loss of the issuer before restriction. Only issuer exit recorded. Access remained open. All three units inactive, staging retired and stock verified. |

CPU workers used real pipes and watchdogs. CUDA work, gateway events,
board readings and interior callback times were simulated. Only archived
run edges and recorded usage groups were used as observations. The
unchanged L611 rows 4 and 5 fail the service screen even without Kraken.
A separate stable simulation duplicated a control response to exercise
the last pair. It carries no performance credit.

## Locked scenarios on one OBS activation

Keep the existing isolated calibration and three distinct pairs at
1 per mille on all four ranks. Controls have the same workers held.
Use visible groups 3, 12 and 22 in order. Match input, 256 cached tokens
and 192 output tokens. Keep the 5% cost and 97% rate screens per pair.
No averaging away a failure. No repeated request or permit. Preserve
each complete response even if its measurement fails.

Within a load only a proven local skip before any positive write can
advance to another independent pair after intact delivery, corroborated
zero work, full retirement, fresh protections and sufficient reserve.
Unknown delivery, partial grant, pressure, quality regression or lost
evidence ends dependent work. The original C return is independent of
the exercise. A production C without the dedicated admission and OBS
signals cannot authorize a live pulse. No GPU overlap, sustained rate
or pool acceptance is claimed by this rehearsal.
