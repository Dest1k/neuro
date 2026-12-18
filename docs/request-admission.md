# Request admission and worker evidence

## Integration contract

Use one `Writer(path).owned()` for a private local state file. Pass that
writer to `RequestGate(writer, Policy())` in the trusted ingress process.
Every worker in a coupled TP group reads the same file. The fleet test has
separate files under one arbiter to exercise per-device commands. No other
controller may write to those paths.

1. Call `ticket, = gate.arrive()` before dispatch. Record
   `ticket.request_in_ns` as the start of TTFT. This immediately publishes
   zero. Send the request to the model without waiting for the miner or
   a metrics scrape. A retry or replacement gets its own ticket.
2. Call `gate.payload(ticket)` on the first meaningful reasoning or text
   fragment. Ignore role, leading whitespace, usage, empty deltas and pings.
3. Call `gate.disconnected(ticket)` on an uncertain cancellation or timeout.
   Keep the ticket open until backend completion or cancellation is known.
   Then call `gate.end(ticket)`. Duplicate events are harmless.
4. Use one independent sampling thread for `gate.observe(read_snapshot)`.
   Read and parse fresh scheduler metrics inside the callback. A stale
   scrape cannot grant work to another cohort. KV pressure and probe
   penalties survive a request change. Positive NIF1 preparation and retry
   sleeps occur outside the ingress lock. The atomic commit is serialized.
5. On event source loss call `gate.lost()`. Restart only after
   reconciling outstanding requests. Stop the sampler before releasing
   the writer. This contract requires the sampler and ingress to share
   lifetime. A disconnected remote event source without a liveness signal
   or clients bypassing ingress invalidate the guarantee.

Writer failure latches the miner off and dispatch continues. A failed
replacement attempts to remove the exact previous grant owned by this
writer. If storage is unavailable the old frame can survive until its
350 ms expiry. This expiry provides no bound on outstanding CUDA work.

The default mode holds while any request is open. Full duty needs at least
three fresh idle observations spanning at least 350 ms. Adjacent samples
must be strictly less than 350 ms apart. RequestGate passes integer
monotonic nanoseconds through both comparisons. See the [gap replay and
boundary checks](gb202-gap-replay-20261218.md). Decode experiments require
`decode=True`, measured ITL, a configured budget, matching request counts
and payloads on every open stream. The standalone metrics CLI lacks
ingress events. With frozen idle gauges it can still grant full duty while
a request is invisible. The original two-stream replay at 240–880 ms
now stays at zero using the default policy.

## Worker protocol

Use `--progress --inference-state FILE --drain-events` on the dedicated
CUDA worker. It accepts a single attempt at a time. The final check after
CPU preparation bypasses the poll cache for every controlled launch,
including workers with drain events disabled. Without the event stream
a controller cannot claim a confirmed drain. Earlier permits can still
be cached for up to 3 ms while waiting. Keep the resident context by default. Manual pause now services file expiry and optional
reclaim. The command heartbeat remains NIF1.

```text
NDRAIN1 sequence seen admitted submit done ack
NRESUME1 sequence first_done first_admitted previous_done
```

All times use monotonic host nanoseconds. Map the exact sequence of each
worker to the request epoch. An overwritten sequence has no confirmation.
The synchronous compute thread reports a fresh zero after reading it.
The last work triple is all zero before the first attempt. Submit measures
entry to the host callback. Done measures successful return after stream
synchronization, including winner readback. The coordinator checks the
result before the worker confirms it. An in-flight attempt can delay both
seen and ack. Work may reach admission between publication and observation.
There is no device-wide synchronization for telemetry.

The controller publishes a zero-duty trim before spawning each worker.
The worker can miss it if a later command is already available. When
recorded, this initial `NDRAIN1` has the sequence immediately before
the first logged command and three zero work times. Its ACK must follow
or equal observation of the trim. Another command may already have been
published, but the next observed hold, compute admission or pipe closure
cannot predate the ACK. Until the first `NRESUME1`, holds still report
zero work and that resume must cite zero as its previous completion.
Exclude the startup ACK from request counts and latency samples.

For each hold, the last completed work must remain unchanged across
heartbeats and match the previous completion at resume. The first
post-hold compute must follow a positive frame. A stale ticket can
complete real computation without earning proof credit. CPU proof
processing can also finish while GPU admission is closed. Missing
acknowledgements, a worker exit or an error cannot substitute for drain.
An ACK covers this worker's compute stream only. It says nothing about
free VRAM, other applications or pool acceptance.

## Windows development measurements, 2026-12-17

One RTX 5080 Laptop, driver 617.14, one leased GPU, compact 1536 by 5120.
[Per-cycle data and completed tile counts](worker-drain-windows.json)
include the worker hash. The loopback job uses target one. No model or
external pool was involved. Use a fresh private output directory per run.

```sh
python -IB tools/bench_worker_drain.py --miner "$EXE" --device 0 --cycles 24 --output "$OUT"
```

The first two trials stopped early on controller failure. The instrumented
repeat identified Windows error 5 on a positive rename. Retrying grants
alone still failed on a zero heartbeat. The final writer uses
[FileRenameInfoEx](https://learn.microsoft.com/en-us/windows/win32/api/winbase/ns-winbase-file_rename_info)
with [replacement semantics for open readers](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/ntifs/ns-ntifs-_file_rename_information)
after a Windows sharing failure. The native reader shares delete access.
A separate reader denying that access can still prevent replacement.
The shared-reader regression completed 75 replacements on Windows.

The corrected runs used 24, 64 and 64 cycles. Each used one PID through
every hold and return. Every request sequence matched. All three raw logs
replayed without a changed completion during hold or an unconfirmed return.

| Time in ms, 152 cycles | p95 | p99 | Maximum |
|---|---:|---:|---:|
| Entry to published zero | 1.225 | 1.560 | 1.733 |
| Entry to hold seen | 1.467 | 2.025 | 2.167 |
| Last callback tail after entry | 1.231 | 1.400 | 1.440 |
| Entry to drain acknowledgement | 1.467 | 2.025 | 2.167 |
| Confirmed end to first completed attempt | 395.445 | 398.988 | 402.654 |
| Full grant start to first completed attempt | 22.389 | 25.541 | 26.691 |

Nearest-rank p99 drain is the second slowest observation. Its adjacent
ranks are 1.520 and 2.167 ms. Cycles within a process are correlated.
These observations do not establish a population p99 or a four-GPU SLO.

## Isolated full grant and standalone batch

Use the same binary and job. Run only on an exclusively leased idle GPU.
The controlled rate test uses a fixed full heartbeat and cannot yield to
real requests. The batch test uses the standalone path. This screening
order was B, G, G, B with 22 seconds each and 6 seconds of warmup.

```sh
python -IB tools/bench_panel_rate.py --miner "$EXE" --device 0 --compact --seconds 22 --warmup 6 --batch
python -IB tools/bench_panel_rate.py --miner "$EXE" --device 0 --compact --seconds 22 --warmup 6 --controlled
```

| Mode | Steady attempts | Steady TMAC/s | Approximate whole-run J/TMAC |
|---|---:|---:|---:|
| Standalone batch | 40,128 and 38,880 | 80.065 | 1.075 |
| Controlled 1000‰ | 28,703 and 27,045 | 56.342 | 1.488 |

The measured gap is 29.63% of batch throughput. Equivalent time per
completed attempt is 402.3 and 571.7 µs respectively. This comparison
combines queue depth, per-attempt admission and launch costs. Temperature
rose from 54 to 74 °C. Sampling NVML board power every 200 ms covered
21.94–22.11 seconds per run. The energy estimate integrates those samples
with the trapezoid rule against full-run completed tiles. The cumulative
energy counter implied 115–818 W despite 83–84 W from power samples and
was rejected. Energy per independently verified solution remains open.

The next experiment should separate file admission and CPU preparation
from the synchronous GPU callback on the same worker. Count misses and
hits separately. Test one immutable CPU lookahead slot only if preparation
explains a material part of the gap. Keep GPU queue depth one. Reject any
gain that breaks the revocation or ledger tests. Keep test.21 as the
previous packaged fallback.

## Fleet qualification and parity

The [fleet harness](fleet-window.md) saves the command trace, request
epochs and chunk times. Enable `drain_events=True`. The verifier replays
the raw outputs even if a capture already contains a summary. For each
epoch take the worst ACK over all four distinct workers. Verify physical
GPU mapping separately on the leased host. Use `--qualification-limits`
with a preregistered JSON object matching `fleet_qualification.Limits`
to require qualification. The default CLI exit status covers proofs only.
Report proof, measurement, drain, inference SLO and sample sufficiency
separately. Missing error counts or server token intervals cannot be filled
from averages. SSE gaps measure client chunk spacing. Token throughput
uses the union of active spans starting at ingress.

For a new correlated trial, preregister `require_request_ids: true` in
the external limits file. Keep its digest and the ordered request plan
outside the capture. Give each `run_once(request_id=...)` invocation a
fresh nonzero 128-bit random ID encoded as 32 lowercase hex digits. This
includes warm-up, each concurrent slot and the final control. The optional
`X-Request-Id` header leaves the prompt unchanged. A missing, repeated or
different echo aborts the stream before payload feedback. Require one
terminal choice, one usage record, DONE and EOF. Client latency ends at
DONE. Waiting for EOF can extend the pause before the next request.

Check `qualification_scope` in the replay result. Historical untracked
captures keep their numerical comparison (`reported_metrics_only`).
Strict limits reject captures stripped of all IDs (`request_ids_missing`).
Partial or duplicate bindings are invalid. A complete `client_echo` alone
leaves `server_evidence_missing`. The [independent server reader](fleet-server-evidence.md)
requires a separately trusted manifest, exact final token commits and complete
error coverage. Inline intervals and error counters cannot override a missing
or rejected record. Proof,
worker drain and client measurements remain available independently.
Before accepting a real window, verify a one-to-one binding through
the proxy to final engine commits and uninterrupted error coverage over
the same window. Several tokens sharing one step timestamp cannot
establish individual server intervals.

Before a new TP4 window, fix the model, physical UUIDs, power policy,
request trace, order, A/A noise budget, minimum samples and p99 limits.
Compare no worker, resident zero, idle-only and finally adaptive decode.
Initial screening targets are p99 drain at most 5 ms, p95 TTFT and ITL
increases at most 5%, throughput loss at most 3%, and no new errors,
OOM or preemptions. Use independent held-out data before release.

For a four-worker recording, check the device map with
`tools.fleet_identity.verify_identity(report, plan, frames, first_ns, last_ns, max_gap_ns=...)`.
Keep the plan and all observations private. Each plan row records
`device`, full GPU `uuid`, PCI `pci` (domain:bus:device.function), worker
`pid` and process `start_ticks` since boot. Record the mapping independently
when the workers start. Each observer frame has a monotonic `time_ns`
and four `cards` with the same fields. Match by device index. UUID hex
case and four- or eight-digit PCI domains may vary. Reject duplicate
bindings, PID reuse, missing cards or changes anywhere in the recording.

Use the request clock for coverage. In a pipe run, observe the workers
from `report["frames"][0]["start_ns"]` through
`report["frames"][-1]["end_ns"]`, including holds and pauses.
Capture both edges before pipe shutdown. Pass the separate observer
frames to the verifier as `frames`. Require strictly
increasing times, both boundaries, an observation in the closed window
and bounded gaps across it. Groups 1–3 precede worker startup and group 7
follows shutdown. Check the baseline board mapping separately.

To check that each process started by its first observation, record the
capture host's `boot_id`, `clock_ticks_per_second` and `boottime_ns` on
every observer frame. The boot ID and tick rate must stay constant as
boot time increases. Partial clock records fail. When all three fields
are absent throughout, ticks only identify process generations. A successful check
returns the plan's index-to-UUID map for energy analysis. It cannot
establish that a worker actually used the reported GPU.

For offline board energy, call `tools.fleet_energy.summarize_energy(samples,
devices, first_ns, last_ns, max_gap_ns=...)`. Map each integer index to
one full `GPU-...` UUID and use a common monotonic clock. Each sample
contains `device`, `uuid`, `time_ns`, `power_mw`, `temp_c`, `used_bytes`
and `total_bytes`. Keep the raw samples and UUIDs private. Fix the acceptable
sampling gap before capture. The limit applies to the full gap even if only
part of the segment falls in the window. Keep observations on both sides
of each boundary or exactly on it.

The function integrates linearly interpolated board power over the requested
window. It reports joules and time-averaged watts per device and in total.
Temperature and memory peaks require an actual observation inside the
closed interval on every device. Incomplete evidence raises `ValueError`.
During shared inference these figures include all GPU workloads. Compare
them with a matched baseline. This calculation does not grant qualification.

For the four-card request comparison, use
`tools.fleet_phase_energy.summarize_phase_energy(report, samples, devices, max_gap_ns=...)`.
It measures baseline groups 1–3 and controlled groups 4–6. Each group
starts at the shared request ingress and ends at the final DONE. Both
HTTP streams of each pair must overlap. Their tokens add together while
their shared time counts once. Warm-up, post-check and idle intervals
between groups contribute no energy, time or peaks. The gap limit still
applies to any sample segment crossing into a measured group.

Each phase reports total board joules, active nanoseconds, mean watts,
completion tokens and joules per completion token, with group and card
details. Mean watts use the total active duration. The token denominator
excludes prompt tokens. Compare the energy results separately from proof
acceptance, inference latency and miner throughput.

For parity, keep `receipt_ns.json` beside each manifest. Pass the
chronological captures to `verify_panel_receipts.py` with repeated
`--verify-dir`, then pipe the result to `paired_panel_stats.py`. Use the
same target, header per quartet, duration and analysis interval [0,T).
Deduplicate the verified job, both commitments and exact coordinates.
One independent pair consists of alternating SNNS and NSSN quartets.
The paired Fieller interval needs independent pairs and approximately
normal contrasts. Freeze the number of pairs before collecting them.

Rechecking the four historical test.20 full windows found 245 unique
NEURO and 258 SRBMiner solutions in 220 seconds per miner, R = 0.950.
The [original steady windows](compact-pipeline.md) were 198 and 233.
The rounded archive only supports descriptive full-run analysis here.
This is one quartet, without a finite paired confidence interval.
Parity remains open until the lower 95% bound reaches one under comparable
conditions. A claim of superiority requires the lower bound above one.

## Admission with drain reporting disabled, 2026-12-17

The final permission check had reused a cached positive grant for up to
3 ms when the worker ran without `--drain-events`. A Linux regression
case reproduced an immediately published zero being ignored. The final
check now reads NIF1 after preparation on both paths. Tests also cover
a deleted permit and an invalid update to a fresh partial grant. This
adds the cost of a fresh read on the previously uninstrumented path.
The earlier timing measurements with drain reporting already paid it.

[Windows observations](worker-gate23-windows.json) use a single RTX
5080 Laptop and one persistent process per series. The local v3 job
has target one and synthetic request arrivals. The two runs intentionally
differ in hold duration.

* Without drain events all 12 cycles stopped advancing the completed
  tile counter during the sampled hold and resumed on the same PID.
  There were 48 samples at zero duty. The `--plain` check uses a 275 ms
  hold, skips the first 25 ms and requires at least two identical progress
  samples per hold followed by new work. It leaves `drain_ok` unknown.
* With events all 24 sequences had a confirmed zero and a corresponding
  resume. From request entry the longest positive tail of the synchronized
  callback was 1.491 ms. Drain acknowledgement p95 was 1.617 ms, maximum
  3.133 ms. The nearest-rank p99 is the maximum at this sample size.
  First completion after release took up to 397.294 ms including policy
  cooldown, up to 24.007 ms from the first positive grant. No writer
  commits failed. A genuine TP4 tail requires a separate four-GPU run.

Use a fresh output directory per invocation under the same lease rules.
The first command checks sampled progress only.

```sh
python -IB tools/bench_worker_drain.py --miner "$EXE" --device 0 --cycles 12 --output "$PLAIN" --plain
python -IB tools/bench_worker_drain.py --miner "$EXE" --device 0 --cycles 24 --output "$EVENTS"
```

The [compact measurements](controlled-profile.md) describe the separate
controlled rate, standalone proof comparison and rejected kernel variants.

## Request group timing

Replay checks the order of all eight groups. The warm-up (0) must finish
by the first baseline entry, and the post-check (7) must wait for both
requests in group 6 to finish. Only groups 1–3 and 4–6 contribute to
the baseline and controlled statistics, respectively.

The next group may enter on the preceding group's last completion tick.
Within groups 3 and 6, both requests share one entry timestamp. Their
HTTP dispatch times can differ, but both must start before either
finishes. These checks use the recorded timestamps without imposing a
minimum gap between groups. A timing conflict prevents qualification
while leaving the independent proof and drain results available.

## Joint decode qualification

A window with decode enabled must now show useful work during generation.
The offline verifier replays NRESUME1 records, per-device counter samples
and independently checked receipts. It only counts a receipt bracketed by
increasing, partially permitted counters on its own GPU inside an active
decode grant. The interval starts after all first payloads in the batch
and ends by the last payload, another hold or grant expiry. Intersecting
streams and adjacent counter brackets cannot double-count a receipt.
Coverage is required on every device. A sparse GPU need not find a proof
in every short batch. Per-device counts are reported separately.

In both modes, a worker can produce at most one solution per attempt.
For each device, the receipt count must agree with the numbers found,
submitted and accepted, and must fit within that worker's attempt count.
Unused attempts on another device cannot cover a discrepancy. Excess
receipts invalidate the measurement while preserving the proof and drain
verdicts. A proof failure does not remove a receipt from this check.

For four-device captures with drain events, replay also compares all
nine counters in each worker's final output line with `result.json`.
The native summary must appear exactly once and end with LF or CRLF.
Missing, truncated, duplicate or inconsistent summaries invalidate the
measurement. The offline proof check and drain replay remain independent.

For the same four-device captures, every receipt must fall between the
later completion of the two baseline requests in group 3 and the entry
of the post-check in group 7. Both bounds are inclusive. These are outer
bounds on when the local peers could receive a frame. A queued submission
can arrive during shutdown, and its receipt does not identify when the
attempt ran. Replay checks these bounds even if drain reconstruction fails.

For both samples around a receipt, the reported duty must match a
partial decode grant for that device in the same resumed period. Replay
uses the publication start as the earliest possible observation and
expires each grant 350 ms later. A writer can finish sending a renewal
before the worker reads it. The previous duty can therefore persist
within its own lifetime, even across several renewals. Once the samples
establish a newer command, a return to the old duty requires a new
publication. A zero sample ends credit until another confirmed resume.
These checks establish a possible order of reads. The capture has no
per-device read timestamp for a renewal.

This is evidence of overlap. A receipt can lag its attempt, so the report
retains `proof_attempt_linked=false`. Idle-only work cannot qualify decode.
When exact server ITL is requested, missing intervals on any measured stream
invalidate both the latency verdict and sample sufficiency. The sum of the
intervals for each request must fit between HTTP dispatch and completion,
allowing one nanosecond for rounding the total. Buffering can shorten the
span between the first and last SSE chunks, so that span cannot bound the
server intervals. Implausible intervals fail qualification while preserving
the independent proof and drain checks. SSE chunk gaps remain a separate
metric. The harness alone cannot supply server token times or error counters.
Missing evidence leaves the respective checks unpassed.

## Replaying individual holds, 17 December 2026

Each positive publication is checked, including renewals without a new
NRESUME1. Until request end only partial decode grants may follow the
last first payload of the batch. The last payload can precede request
end. A full grant in that gap fails replay. After request end the first
full grant must respect the controller's 350 ms quiet period.

After a decode grant, a fresh zero requires another drain ACK before
the next grant, even if the worker finished no attempt during decode.
Consecutive ACKs without a completed resume must repeat the same
admission, submission and completion times. The next `NRESUME1` must
refer back to that completion.

The first ACK after `NRESUME1` can still describe that same attempt.
In that case its admission and completion must match the resume.
The resume omits the submission time, so replay can only check that
it falls between those two times. A later attempt may start at the
previous completion tick. If it also finishes in that tick, all three
times coincide.

For each controlled batch, replay checks every worker from the earliest
HTTP dispatch (exclusive) through the last stream's first payload
(inclusive). A report at dispatch could predate the hold. Each worker
must supply at least two samples spanning at least 75% of that interval,
with no gap over 200 ms, zero duty and no increase in the tile counter.
Missing coverage invalidates the measurement. Proof and drain results
remain independent.

Both modes require raw progress samples from every worker. For each
acknowledged pause, replay checks the samples from the first ACK up to
but excluding the next positive publication. A zero heartbeat keeps
the same pause open. The counter must remain flat and duty must stay
zero. Idle-only requires at least two such samples per request on
each card. A short pause between decode probes can contain no samples.
In that case the event log still has to establish the transition.

A contradictory sample invalidates the measurement. It cannot by
itself establish when a GPU kernel ran, since host accounting may
finish after the callback. Report verified proofs separately.

## Continuity across requests, 17 December 2026

The worker retains its last successful completion across requests. A
synthetic fourth worker reset this timestamp to zero on the last pair of
streams. Its subsequent resume echoed zero, so checking each epoch alone
accepted the reset. Replay now compares completions across the whole
worker log. The summary check also retains each PID's last confirmed
idle completion. An unchanged value is valid when no further work ran.

For the same PID, a newer attempt must start at or after the previous
idle completion. Copying an older admission or submission time into a
fresh completion invalidates the ACK. If the worker reports the same
attempt again, its original admission can precede that completion.
All three times may coincide on a coarse clock.

When decode runs before the idle recovery, the summary's first resume
can describe decode. The later idle admission must follow both that
compute and the end of the request. Use the worker's idle `NRESUME1`
record for the exact admission time. An invalid ACK prevents drain
qualification and leaves the independent proof verdict available.

Run the CPU regression without a server or GPU.

```sh
python3 -IB -m unittest discover -s tests -p 'test_*fleet*.py' -k tp4 -k forget
```

Four simulated compact workers use real private pipes. The paired streams
signal first payloads at 60 and 600 ms. With decode disabled, all four stay
paused through completion. A synthetic 6 ms ACK on the last worker exceeds
the 5 ms screening limit. A missing ACK, a reset history and a broken
fourth pipe each prevent acceptance. Server ITL remains unknown in this
fixture. The single-device high-hit logs still replay with all 64 cycles
and 288 independently verified solutions. TP4 timings remain unmeasured
for this candidate.

## Timing the last TP4 acknowledgement

For a separate diagnostic capture, pass `attempt_timing=True` and
`drain_events=True` to `bench_fleet_window.run_window` with four devices.
Both control transports support this option. It adds host checkpoints
and sampled CUDA events. Use an untimed control under matching conditions
for rate comparisons. The default capture and replay omit timing fields.

Offline replay checks the seven [NHIT1 timestamps](permit-pipe.md#locating-a-slow-acknowledgement)
against each worker's final count and uses the reconstructed drain events.
Check `timing_ok` separately. Missing, malformed or excess records, overflow
and a failed drain replay prevent a timing summary. A worker with no hits
needs no NHIT1 rows. That alone cannot confirm that profiling was active.
The proof, measurement and drain verdicts remain independent of timing.

`hit_timing.epochs` reports the latest ACK and all PIDs sharing it per
request group. Only an exact nonzero callback completion time on the same
device links an ACK to a hit. For each match, stage overlap starts at the
later of request entry and callback completion and ends when the worker
observes the hold. Any remaining time in that interval is unattributed.
Overlap alone does not establish a cause.

Each match includes a zero-based `hit_index` in the worker's complete
NHIT1 history, ordered by callback completion time. `first_hit` is true
only at index zero. A warm-up hit counts even if it preceded every hold.
This label describes the recording order and cannot establish cache state.

`hit_timing.all` counts all groups once. `hit_timing.slow` selects worker
ACK minus entry strictly over 5,000,000 ns, even when the ACK fails the
screening limit. Only a single latest worker with a match contributes
durations. Ties and unmatched groups have separate counts.
In both summaries, `first_hit_epochs` and `later_hit_epochs` partition
`matched`. Two holds linked to the same hit count as two epochs. Tied
workers keep their individual hit labels without adding to either count.

`hit_timing.by_device` uses each worker's full NHIT1 history, including
warm-up. Each hit contributes once regardless of how many holds matched
it. Each device entry gives `count` and the earliest hit's six full stage
durations in `first_stage_ns`. For the remaining `later_count` hits,
`later_p50_ns` and `later_max_ns` report each stage independently in
nanoseconds. The p50 uses nearest rank, taking the lower middle sample
for an even count. An empty sample has a null duration map. Stage maxima
can come from different hits.
