# R43LIVE359 · first controlled decode attempt

[The current switch](STOCK397.md) uses the normal C service and a passive observer.

24 December 2026. Seven prior TP4 full-yield comparisons are the reference.
The [next checkpoint](LIVEC386.md) is r43/1214 answering on four GPUs
with a passive observer, phase data and measured overhead against clean C.
After that comparison proceed directly to useful Kraken work during
DeepSeek generation, subject to the existing service and hardware limits.
Preserve the running C configuration, all
hardware limits, data and access controls. Astra alone controls the site as of 25 December. Sol is in reserve.
The existing mandate and independently tested recovery apply to each
operation. A queue event, this kit and its tests confer no admission.
See [stopped-C recovery](SAMEBOOT367.md) for the limit of the previous
control schedules and the offline calculation before a switch.
See [passive counter timing](PASSIVE372.md) for what a logger can establish
about a group reaching the client before or after a counter update.
The [r43 output replay](ORIGIN374.md) separates retained step tokens from
the DELTA formed for handoff. Neither count establishes client delivery.
The [collector replay](COALESCE376.md) checks both generator read paths
and keeps native output flowing if the observer loses a span.
The [usage replay](VISIBLE378.md) bounds how many whole outputs match a
counter and distinguishes useful content from a live progress signal.
The [two-stream replay](OPPORTUNITY380.md) measures client timing in the
seven prior pairs and identifies a difference in request spacing.
The [passive join](JOIN382.md) ties the decision to both received callbacks
and quantifies its final callback and total cost separately.

## Order and controls

1. While open, check the exact r43 build, logger signatures, actual KV and
   free memory on **each** rank, isolation, saved C and the independent way
   back. Reserve a finite window including full restoration and verification.
   Before restricting access arm that recovery, then use the normal notice,
   drain through delivery, isolate all paths and clear existing miners.
2. On the same fixed synthetic profile measure clean C. Record input order,
   concurrency, scheduled arrival offsets, warm state, actual prefix hits,
   output count and verification. Repeat with only the passive logger. If the
   plugin stops reporting, restore C and diagnose before another operation.
   The first observation needs no mining or hardware time sharing.
3. Before any partial trial also measure matched full HOLD. Freeze the
   controls and thresholds in the operation evidence. Keep C, observer-only
   and HOLD separate. Measure a cold, isolated attempt with no user request
   to establish memory, callback duration and revocation behaviour. If that
   path is too slow, isolate device initialization from launch before a
   concurrent trial. CPU readiness alone cannot establish GPU readiness.
4. Only with verified protection, use one synchronous attempt at the minimum
   positive NIF1 setting on selected ranks. The other ranks remain held.
   Advance 1 → 2 → 4 if needed. A fresh operation and generation are required
   for each new exposure. A setting of 1 in 1000 controls pacing, not a
   guaranteed SM allocation or actual fraction of GPU time. The one-shot
   path explicitly cannot establish sustained throughput. Determine scaling
   from measured duty, overlap, service quality and useful calendar work.
5. On new demand, queued work, pressure, telemetry loss, any stream ending,
   missed deadline or operator stop, revoke immediately. Preserve the pending
   reply and account for verified work exactly once. Confirm all drains and
   context release. Trim alone does not destroy a resident CUDA context.
   Use the existing LIVE19 exit handshake on normal exit. Independent
   recovery must also handle a fatal exit without that handshake. Restore
   service as soon as C and its protections have been verified. Reconcile
   an unknown outcome before considering another operation.

## Which C memory measurement applies

Keep the accepted context, KV policy and concurrency. The [initial C
comparison](../../../../docs/inference-c-comparison-20261218.md) recorded
143 MiB free during the wave and 144 MiB in a later snapshot. Those values
cannot determine whether resident work fits on the accepted configuration.

On 18 December the [accepted r43/1214 C](../../../../docs/inference-pair-service-20261218.md)
had `VLLM_SPARSE_INDEXER_MAX_LOGITS_MB=256` in all four processes, an internal
window of 1,048,576 positions, at most ten sequences, and an estimated KV
capacity of 3,719,907 tokens across the engine. The [long-input series](../../../../docs/inference-pair-million-20261218.md)
included three cold requests of 1,048,512 input tokens and one warm repeat.
The minimum sampled free memory was 4,547 MiB **on each GPU** with both miners
off. Short peaks between samples could be missed (maximum gap 264.04 ms).
The parallel controls used shorter inputs. The 3,584 MiB reference applied
with miners stopped. Separate before and after snapshots around SRBMiner
startup showed 4,548 and 3,403 MiB free per GPU.

A different workload in [PAIR25](../../../../docs/gb202-live19-pair25-20261223.json)
on 23 December reached a whole-window minimum of 5,642 MiB per card in both
arms. The trial phase minima across devices were 6,787 MiB for clean inference
and 6,193 MiB with Kraken on GPU0 using full yield. These are historical
measurements under different workloads.

On 24 December [PAIR329, leg B64](../window238/PAIR329.md) used two short
parallel requests with full yield. Its CPU observer tracked each Kraken
worker separately. The table covers only samples with that worker present.

| GPU | Observations | Minimum free MiB | Peak context MiB |
|---|---:|---:|---:|
| 0 | 2,792 | 6,193 | 588 |
| 1 | 2,793 | 6,193 | 588 |
| 2 | 2,793 | 6,193 | 588 |
| 3 | 2,791 | 6,193 | 588 |

The full B64 window closed at 13:25 MSK. Its 2,940 board samples gave a
whole-window minimum of 5,642 MiB per card including stock operation. The
held phase had a 6,787 MiB minimum across devices. The window evidence
pinned by [PAIR342](../window238/pair342.py) binds worker SHA-256
`04746392acadca9f3ca5ae57eea0e1b507e7b102771cacee3d738a6f428ecfef`.
This short-input run did not measure simultaneous decode or repeat the
million-token workload.

For a current decision use Astra's live readings by rank. Bind each sample to
the running configuration, GPU, time, load, observer and miner state. Keep
the open-service snapshot separate from the minima and maximum sampling gaps
in each controlled phase. Apply the existing protections to the least free
card. Do not infer the available budget for a new CUDA context from a past
minimum or a single snapshot.

## Passive logger

Build against the bridge244 directory at
`d2f7639773139075587fd3abd2b791c09eee68e5`. Three files are pinned. The
staged directory exports just the lazy STARTUP263 entry point through
distribution metadata. No changes to the installed vLLM tree are needed.

```sh
d=tools/experiments/gb202/decode359
python3 -IB "$d/kit359.py" "$NEURO_BRIDGE244_DIR" "$NEW_DIRECTORY"
(cd "$NEW_DIRECTORY" && sha256sum -c SHA256SUMS)
```

Mount the checked directory read-only in the experimental frontend's import
path. Preserve other plugins and verify discovery of exactly one startup263.
Use enabled statistics and `--enable-logging-iteration-details`. Use a fresh
private `NEURO_BRIDGE244_CHANNEL` and positive `NEURO_BRIDGE244_GENERATION`
in the same network and clock namespaces. Start the passive reader first
and verify its bound event before the first callback.

```sh
python3 -IB "$NEW_DIRECTORY/reader359.py" --bridge-dir "$NEW_DIRECTORY" \
    --max-seconds "$CAPTURE_SECONDS"
```

The finite capture must span the actual reload, warmup and measurements.
A gap of 350 ms expires the observation but keeps the socket open. A lost
reader permanently disables the lazy writer for that generation. Never
rebind it as a retry. The report is always HOLD. Inspect gaps, missing
details, dummy and mixed steps, frontend lag, delivery time, iteration
continuity and actual transitions. Only the last 256 runs are retained.
An engine index of zero is a DP observation shared by TP4. It does not
prove per-device execution. Do not feed the report to the actuator.

## Separate one-shot build

The ordinary path keeps its original behaviour. Use a fresh build tree with
the project's verified proof dependencies. This include enables
`NEURO_DECODE_ONCE` in the gate, engine and coordinator together.

```sh
d=tools/experiments/gb202/decode359
cmake -S . -B "$BUILD" -DCMAKE_BUILD_TYPE=Release -DNEURO_ENABLE_PROOF=ON \
    -DNEURO_ENABLE_CUDA=OFF -DNEURO_PIPE_WAKE=ON -DNEURO_PIPE_RECHECK=ON \
    -DCMAKE_PROJECT_INCLUDE="$PWD/$d/once359.cmake"
cmake --build "$BUILD" --target decode359_native_pulse_test decode359_engine_once_test
"$BUILD/decode359_native_pulse_test"
"$BUILD/decode359_engine_once_test"
"$BUILD/decode359_engine_once_test" --stop-at-prep
python3 -IB -m unittest discover -s "$d" -p 'test_*.py'
```

For the isolated CUDA build use another directory, CUDA enabled, architecture
`120-real`, static CUDA runtime and only the `live19_miner` target. Its
generated frontend requires a local synthetic profile, progress, pipe,
NDRAIN2 generation, stop file, bounded worker lifetime and exit channel.
No batch, attempt cap, standalone miner or pool submission in this probe.
Worker lifetime is distinct from maintenance time. For the Python tests set
`NEURO_BRIDGE244_DIR` and `NEURO_CLIENT_DIR` to the verified bridge and the
private B64 synthetic client source directory. Without these, fixture tests
are explicitly skipped.

An initial trim HOLD is followed by warm HOLD. While held, one CPU panel is
prepared, with cancellation and control service retained. The issuer emits
`NPREP1 sequence monotonic_ns generation` before acquiring a compute lease.
Do not start a client until the selected workers are ready. Keep a continuous
chain of acknowledged warm zeroes while waiting for first useful content.
The first positive record spends the process opportunity, even on failure.
After admission, the worker checks the input again immediately before the
callback. The conservative 5 ms **entry** budget includes millisecond
rounding. It cannot stop a CUDA kernel already executing. A late revocation
before entry cancels the attempt without a fabricated resume. Shutdown
after preparation also settles the reservation.

`stage359.prepare` creates a new local copy from two pinned files. Supply
unchanged dependencies separately. The client reports completed body send,
nonblank content progress and termination on its inherited packet channel.
The full delivery check still waits for the response, digest, EOF and child
exit. Earlier serial delivery callbacks arrived too late to control decode.
The operator must call `Capture.close` on loss and provide immediate revoke
independent of client finalization. A missing sequence invalidates progress.

`publish359.Publisher` owns the four ordered writers at the point of the
decision. An external single owner must bind the active gateway cohort, fresh
contiguous engine snapshots, memory/thermal guards, stream deadlines,
independent stop mechanism and a unique spent operation. Convert BOOTTIME,
MONOTONIC, wall time and device timestamps conservatively to one measured
domain. Reject skew, discontinuity or an unbounded interval. The legacy
350 ms heartbeat expiry alone is insufficient. Supply a verified cutoff
including outstanding work. The observer and the CPU fixtures cannot
supply that proof. Revoke on the earliest trigger and recheck all ACKs.

## Prespecified pilot screen and reporting

Use `quality359.freeze(C)` for the observer and `freeze(C, HOLD)` for a partial
candidate, before the respective run. For each matched stream allow at most
5% increase over each control in first nonblank useful content, full time,
p95 gap and worst gap. Require at least 97% of control delivered tokens/s
per stream and in aggregate, no new errors and at most 5 ms to drained ACK
from the actual revocation trigger. These are engineering pilot thresholds.
A failure returns the system to HOLD for diagnosis. A small successful series
does not establish p99 or final service acceptance. Report group sizes,
tails and long stalls per stream. Use a verified fixed-output no-reasoning
fixture for this screen. Never reconstruct individual token times from DSpark.

* `timing359` ties readiness to generation and the opening HOLD, measures
  grant to admission/completion, outstanding time and revoke to seen/ACK.
* [yield446.summarize](yield446.py) compares a single revocation across
  one, two or four ranks in a common steady clock domain. Supply the
  earliest revocation time and an independent map of GPU UUIDs and worker
  generations. A missing drain, reused identity, invalid command timing
  or inconsistent preparation time invalidates the result.
  The original multi-rank fixtures reused a worker generation. A replay
  accepted two different devices with the same generation. The corrected
  reduction rejects that case before computing either maximum.
  In a two-rank synthetic replay, rank 0 returned last at 15 ns after
  revocation and rank 1 stamped the last ACK at 45 ns. These are separate
  maxima. The ACK stamp precedes writing the record. A cancelled rank can
  still set this maximum. `ranks_with_work` lists confirmed callback
  returns separately from tile counts, device overlap or pool acceptance.
* [fanout449.summarize](fanout449.py) checks all eight publisher writes
  for a complete one-pulse run. For each selected rank it matches grant
  and HOLD to the recorded commands and splits revoke-to-ACK time into
  time to begin sending HOLD, time from send start to worker observation
  and time from observation to the ACK stamp. The worker may see a command
  before the write returns. In a synthetic four-rank cancellation with
  the real publisher the last ACK took 15 ns (10 + 3 + 2), with no
  confirmed work. A partial or uncertain send has no aggregate here.
* [startspan454.summarize](startspan454.py) uses the same validated
  writes and measures each grant start, worker admission and callback
  return relative to the first grant start. A cancelled rank retains its
  grant offset. Without a confirmed callback on every selected rank,
  admission spread and the last return remain unknown. A callback can
  return with zero tiles. In a synthetic four-rank run, grants spanned
  6 ns, rank 1 entered last with a 10 ns spread across all admissions,
  and rank 0 returned last at 38 ns. Seven tests covered all 16 four-rank
  cancellation patterns and differing event orders. A separate check
  against 1,200 seeded fixtures matched the original host timestamps.
  These offsets cannot establish GPU concurrency or pool credit.
* `overlap359` bounds verified local tiles inside a separately established
  decode interval, and reports whole elapsed TH/s including pauses. Keep
  cancelled, stale or duplicate work out of the verified totals.
* `kernels359` intersects actual device kernel intervals on each GPU and all
  four together. Bind both contexts, rank, full coverage, interval error and
  trace losses. Use identical trace settings on controls. Zero, uncertain and
  missing evidence are different outcomes. Neither a grant nor a nonzero
  request counter proves a device overlap.
  [ATTEST368 replay](ATTEST368.md) documents why the interval summary alone
  cannot attest to a specific pair of kernels executing on the SMs.
  For offline replay, [bound370](bound370.py) checks raw records against an
  independent rank, GPU and context map before calling the same calculator.
* For several non-overlapping decode windows from one capture, use
  [common444.combine_bound](common444.py) with the independent rank map.
  It reports guaranteed overlap duration, number of windows with proven
  overlap and longest continuous span within one window, separately for
  each rank and for the simultaneous four-way intersection. Adjacent
  windows stay distinct. An incomplete rank invalidates its result and
  the joint result. Zero means no positive duration was proved.
  The denominator is nominal decode time. With uncertain window edges,
  dividing by this duration does not give a guaranteed fraction.
  In a synthetic two-window test, the four-way intervals lasted 9 and
  7 ns. Each individual rank exceeded 16 ns in total. In another test
  every rank had positive overlap and the four-way intersection was empty.
  These are CPU fixtures. No hardware overlap or pool credit follows.
* [sweep445.combine_bound](sweep445.py) checks the same independent map
  and summarizes each capture once. This requires a single continuous
  coverage span per rank. Each decode window is then narrowed separately
  by its clock error. A collapsed window contributes zero. Lost records
  still invalidate the affected rank and the joint result.
  Both APIs matched the per-window reference on 1,000 seeded synthetic
  captures, including incomplete ranks and stale bindings. A local CPU
  replay used 64 pairs of synthetic kernels per rank and the first 1, 16
  or 64 disjoint windows. Median elapsed time per call over 12 alternating
  repetitions of each bound implementation was 0.389 vs 0.383 ms,
  4.429 vs 0.401 ms and 19.126 vs 0.656 ms respectively (reference vs
  sweep). This measures offline analysis only.
* Publish accepted pool work per elapsed time only from authenticated
  submission and acceptance records. The loopback fixture provides no such
  measurement. Keep instantaneous, during-decode and whole-run rates separate.

## Local evidence

The CPU gate passed 20 scenarios. The engine with a scripted pool and a real
control pipe passed 42 checks for a single pulse and 24 for stop at readiness.
Both ordinary engine and gate regression suites passed. All 57 Python tests
passed with the pinned sources, including four real anonymous control pipes.
The separate SM120 executable compiled locally. No CUDA execution, service
quality, simultaneous mining or accepted pool result is claimed here.
