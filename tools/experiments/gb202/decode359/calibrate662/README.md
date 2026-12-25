# Resident-C single-pulse calibration · 25 December 2026

**STOP659 remains in force.** This is an offline integration candidate. No production GPU trial, change to C, gateway change, restriction, restart or scheduled launch was made. A result, timer or successful build grants no authority. The old L652 operation, unknown outcome and local stop are left intact.

## Decision

Measure a new four-rank Kraken build against an idle, already loaded C without loading OBS or asking DeepSeek to generate. The experiment uses one local compact fixture per device. It cannot establish decode overlap, production throughput, OBS overhead, pool credit or an absence of user impact. Keep the phase observer in the separate overlap experiment.

[L652](../CALIBRATION652.md) used READY643. The four submit-to-completion times were 106.326–132.978 ms and the common recall-to-ACK times were 103.729–130.484 ms. All four reset-to-release barriers passed at 6.343–12.793 ms. No measurement earned credit. Replaying the saved [relative trace](l652.json) preserved that verdict. Nine corrupted variants were rejected. A 20 MiB cached Bt copy and pack used to be inside the timed callback. Neither the old timing nor the separate CPU reproduction apportions the GPU delay.

The [independent path review](https://github.com/Dest1k/neuro/blob/ee8e433f657ae75c6ac7900ecb43eafa78214d31/docs/gb202-calpath660-20261225.md) identifies the actual dependency as global idle and ingress coverage for C. A fabricated request ID or a phase timeout cannot prove it. The [first-use review](https://github.com/Dest1k/neuro/blob/c81e9057d9999468f82007f577b62e8b3c4e9984/docs/gb202-firstuse667-20261225.md) distinguishes PANEL657 from the measured READY643. PANEL657 already moves Bt copy, packing, transfer, synchronization and kernel attribute queries before readiness. Its normal index readback uses pageable host memory. The call itself can wait for prior work. Launch, driver and synchronization costs remain unmeasured.

## One short window under the STOP659 23:03 amendment

The amendment authorizes Astra alone to run the prepared calibration with notice, temporary ingress restriction and SRBMiner HOLD/restore. It does not authorize this worktree, another operator, an old job or an automatic launch. For a quiet site, plan for **15–30 seconds of restricted ingress** and **one to two minutes through stock verification**. These are engineering estimates. No appointment or automatic continuation is attached.

| Previous full-yield window | Ingress restored, s | Worker span removed, s | With L652 cold body, s | Stock verified, s from original start |
| --- | ---: | ---: | ---: | ---: |
| B57 | 86.497 | 77.023 | 13.753 | 145.658 |
| B63 | 81.595 | 76.910 | 8.964 | 101.903 |
| B64 / PAIR329 | 82.001 | 77.281 | 8.999 | 100.975 |

The third numeric column substitutes 4.279 s for the previous worker span. It estimates the early path and gives no bound on a cold driver, a busy site or recovery. On B64 the observed drain was 1.465 s, HOLD was established by 2.461 s, and the worker started at 4.356 s. Stock verification can continue after access returns. Keep the full existing independent reserve. The 55 s drain ceiling, 40 s private worker ceiling, 192 s intervention horizon and 214 s recovery allowance are safety budgets. The 406 s marker horizon is a safety bound. Reserve the full outer window separately. Return as soon as evidence permits. Defer on existing demand.

1. Provision a fresh exclusive operation only in an authorized window. Bind the exact build, C activation, four physical devices, TP4 PID and birth pairs, gateway generation and reconciled counters. Resolve any incompatible pending operation independently first. No reuse of an old slot or replay of an uncertain command.
2. Use the existing independent resident before any change, including the first notice. Keep the verified C, profiles, gateway and hardware policies in place. The normal maintenance notice and bounded ingress control apply only to a future approved run. Protect direct routes and accepted work. No experimental client, admission slot or model prompt.
3. Require the whole gateway and engine to drain. The status reader observes the same activation, one marker revision and exact admission balance. Historical unknown or cancelled counts require explicit prior reconciliation and cannot increase. Check complete stock metrics for engine zero, stable model identity, no running or waiting work, a stable preemption total and stable token totals. Current C r43 omits `num_requests_swapped`; if the exporter supplies it, it must be zero. A historical nonzero preemption counter is not current demand, but any increase rejects the interval. A monotonic `refused` increase is separately allowed only when every admission, activity, completion, pending, unknown, cancellation and interval field remains unchanged and real protection holds. A 503 decision creates no GPU demand; its counter alone does not prove client delivery. Repeat on HOLD, before the grant and after exit. The operator's independent ingress/STOP latch is primary. A 5 ms sample loop and occasional metrics GETs cannot replace it.
4. Hold only the incumbent mining workload. Leave the inference workers resident. Retain the PAIR329 board checks, rank ownership, thermal throttle and error policies. The stock temperature ceiling is 90 °C. Require the held plateau at or below 75 °C with at least 4096 MiB free on every card for one second. During the pulse require at least 4096 MiB free, below 92 °C, no throttling and samples younger than 250 ms. Use current readings.
5. Persist intent before spawning. Start four private single-use workers under zero duty. The loopback peer never submits to a real pool. Stage the fixed Bt and the raw 4096-byte first sparse mutation before NREADY1. The latter is legal only for attempt zero with a single matching row. The compact layout maps it to slot zero. Both stamps commit after a successful stream sync. Any stale input or failed transfer invalidates admission. No fuse, full-K, scan, index clear, speculative warm-up or ledger credit under HOLD.
6. Collect NREADY1 from all ranks, renew zero, require fresh ACK and NPREP1, then freeze. Create one shared 5 ms deadline at that point. Require all four private watchdogs before the first positive write. Issue at most one 1‰ pulse per rank, with 1 ms reserved for recall. Demand, withdrawal, evidence loss or a partial dispatch terminates the operation. Never retry. Every complete rank needs 61,440 tiles, completion and closing write within the deadline, and ACK within 5 ms of the earliest group recall. A negative margin is an adverse result.
7. Require reset D plus EOF, fresh device absence and E within 300 ms of each reset. Reap workers and confirm no private group. The independent resident owns restoration even on loss of the operator or a missing exit record. No competing cleanup. Verify the unchanged C ranks, original protections, stock state, open gateway and authenticated model list and health GETs (200, 200) plus unauthenticated denial (401). Verify the two admissions and completions. A new demand after reopening may legitimately leave the stock miner yielding. Never interrupt accepted work to classify a test.

## Integration boundary

[The adapter](b64.py) consumes the operation-specific stock primitives, status420 reader and the existing exclusive window. It checks reconciliation, device identity, pre-HOLD and held states and the independent stock252 result. [The controller](stock.py) owns the sequence. [The pulse](pulse.py) calls the protected native Fleet and Safety interfaces directly. Only the zero-duty receipt shape is needed from the publisher protocol. The existing pipe utility may import vllm_signals. It does not install a vLLM hook or require a phase stream. There is no dependency on the operator's chat session or a live engineering agent for return.

The public code has no launcher or default permission. Do not execute a historical PAIR329 job with old identities. The trusted site must supply fresh operator capabilities, the pinned private package, physical board source, verified return resident, exclusive journal and proof of no direct ingress. The window owns claim, independent readiness, isolation, held stock, nonblocking protection and withdrawal, durable records, finish and verified retirement. Only the resident can change access or release stock. The operator must bind the return record to this operation and limit before handing it to the adapter. Failure to establish the resident or to reconcile past unknowns prevents entry. This integration was exercised with isolated capabilities only. No live binding, real watchdog intervention, GPU timing or service qualification is claimed.

## Timing and reproducibility

The integrated [worker patch](latency661.patch) adds host timestamps without new CUDA synchronization. It keeps existing synchronization calls and writes NLAT661 only after worker join and the D/EOF/E barrier. NPANEL1 records attribute checks, cached copy plus packing and the combined input transfer plus synchronization before readiness. The ready interval also contains preparation outside those three marks. NLAT661 partitions the callback through its last pre-return mark into setup, issue, explicit waits and tail. Panel enqueue and index copy are subsets of issue. Blocking inside an async API may be charged there. Read these as host durations. They do not measure kernel occupancy or prove sub-5 ms computation. [The parser](latency.py) binds one record to the rank generation and checks the sums against the outer timestamps.

The initial engineering patch had inconsistent hand-written diff context. Its 12 static and arithmetic checks passed but it did not apply cleanly. The integrated patch fixes that, wires the worker callback and moves raw row staging to the zero-duty path. The current [CPU test](test_panel668.py) extracts the actual patched routines and uses mock CUDA calls. It checks timing partition, bad counters, input shape and stamps, order, partial transfer, sync and cleanup failures, stale or duplicate preparation and exact success output.

In a **disposable local source copy**, apply these patches in order from the repository root. The test-only delta repairs two missing READY643 fixture updates. The production tree stays unchanged.

```sh
d=tools/experiments/gb202/decode359
for file in "$d/warm624.patch" "$d/ready643.patch" "$d/calibrate662/ready643-test.patch" "$d/panel657.patch" "$d/calibrate662/latency661.patch"
do
    git apply --check "$file" && git apply "$file" || exit 1
done
python3 -IBS "$d/calibrate662/test_panel668.py" native/cuda/mining_cuda.cu
python3 -IBS "$d/calibrate662/replay.py"
python3 -B -m unittest discover -s "$d/calibrate662" -t .
```

All 387 files of the isolated build input matched the independently assembled tree. The Linux proof build uses the dedicated once359.cmake project include, WARM624, READY643 and both synchronous pipe controls. The compact overlay enables PANEL657. The pinned index and row upload experiments are off. Both CPU executables were rebuilt with CUDA disabled. All 30 pulse cases and five engine scenarios passed, including STOP, trim, EOF and job invalidation.

The SM120 build used static CUDA 13.0, an explicit 120-real target and a disabled native-device probe. The first repeated baseline builds differed in CUDA object bytes. Stable build paths and per-file random seeds alone did not fix that. With those plus nvcc --objdir-as-tempdir, two clean candidate builds from separate inputs produced the same ELF. Bind each future build by its actual digest. Never reuse this digest as authority for a rebuild.

| Isolated artifact | SHA-256 |
| --- | --- |
| Candidate source set | `709c75ed6edca6b3433a5d124ba70af7eb85837259f5b39d7485fea61a32c90f` |
| Candidate ELF, compile and link only | `bec44de61e64c62ba52046828b49b8d316b466a11b652b5d4f4804d6f04ace41` |
| Private Fleet source with updated ELF pin | `39c8a8b7df9a16ac42b546716cea73680e3aa240456615a2f35425185c5201f6` |

## Isolated results

- 48 Python checks passed, including separate-process recovery on EOF, deadline, missing or foreign evidence, prior unknowns, counter and identity changes, service readback and phase accounting. REFUSED685 covers C r43 without swapped, an optional zero or rejected nonzero swapped gauge, refused-only idle changes and coupled admission/history mutations. Stable historical and increasing preemption totals remain distinct cases.
- The [four-process rehearsal](rehearsal.json) used real local PIDs, pipes, supervisory deadlines, the pinned native controller and synthetic board, gateway and worker data. Ordinary and delayed preparation passed. All 19 adverse scenarios were refused or retained as negative. No second grant was issued. A separate adapter exercise accepted the two normal paths, rejected a foreign generation and retained the late rank as a timing failure.
- The return exercise uses inert service markers. It does not establish physical recovery or the survival of a failed resident. Missing knowledge of worker exit blocks release credit. The stock service, current site state and latency still require independent confirmation for any future authorized window.
