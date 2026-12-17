# Controlled compact mode in test.20

## Selecting the worker

With a 1024² CUDA profile and the [metrics controller](miner.md#inference-first),
use `start-inference-compact.bat` in place of `start-inference.bat`
to try the packed 1536 × 5120 panel. The explicit invocation is

```bat
neuro-miner.exe --compact --inference-state "%LOCALAPPDATA%\neuro-miner\gpu.state"
```

With a controller and multiple GPU workers, pass `--compact` alongside
`--state` to [the fleet launcher](../tools/neuro_fleet.py). The shared
and per-device state paths are unchanged. The explicit 1536 × 5120
CUDA profile can use a controller without the override. Batch queues
remain disabled for all controlled launches.

The [packed compact layout](compact-panel.md) requires about 34 MiB of
explicit device buffers before the driver and context, compared with
about 13 MiB for 1024² and 48 MiB for 1024 × 8192. Only explicit
`--release-context` enables cold drops. The state reader checks admission
before each attempt and again after preparing on the CPU. The normal
3 ms polling interval and the 350 ms expiry still apply. The gate charges
the whole synchronous CUDA call including launch and transfer time.
Larger calls can take longer to drain. The scheduler cannot preempt
an in-flight attempt. Keep the 1024² default on latency-sensitive hosts
until local measurements qualify an alternative.

Close the previous worker before changing modes. The override uses
the existing `.compact1536` journal and appends `.gpuN` under the fleet
launcher. A clean stop saves the exact consumed prefix. Unexpected
termination in controlled mode can skip the rest of the 64-attempt
series. The existing [dedicated batch path](compact-checkpoint.md)
can skip up to 512 attempts. To roll back, press Q, wait for exit and
run the original inference launcher, leaving both journals in place.

## Replaying measured grants

Use the single-device [grant replay](dynamic-duty.md) on an exclusive
Windows GPU lease under a bounded process supervisor. These tests use
the same job, unchanged power and clock policy, stock inference policy
reader and the first device's recorded grants from four-card run 10.
One worker at a time on the RTX 5080 Laptop GPU. There is no model
or remote endpoint during this replay. The recorded schedule includes
partial permissions and three full resumes followed by a missing signal.
Controls use the same executable as the candidate within each series.

```sh
for panel in square wide compact compact wide square
do
  python -IB tools/bench_duty_replay.py --miner "$EXE" --device 0 --panel "$panel"
done
```

One attempt is rows × columns × 4096 MACs, including 8192, 65536
or 61440 tiles per attempt respectively. Both the progress samples
and final counters use the selected shape. For each partial window
include the first completion since the end of the stable hold.
Divide by elapsed time from the first scheduled partial grant through
the last sample at least 10 ms before the next full grant. For resume
compare the first and last samples from 200 to 950 ms after each full
grant. Sum work and elapsed time separately before division. Partial
and resume rates below are trillions of MACs per second.

### Development build

Executable SHA-256 `d637769f56d12d7204ed64979c4f5e8f240a038ffc274b25abf146a6a1fc3cd7`.

| Panel | Total attempts | Partial attempts | Resume attempts | Partial TMAC/s | Resume TMAC/s |
|---|---:|---|---|---:|---:|
| square | 26836 | 144, 98, 9 | 3250, 2993, 2622 | 0.216 | 18.437 |
| wide | 9938 | 146, 72, 7 | 1204, 1141, 1155 | 1.523 | 57.910 |
| compact | 10986 | 128, 61, 6 | 1382, 1379, 1385 | 1.240 | 64.296 |
| compact | 11734 | 129, 74, 7 | 1365, 1285, 1331 | 1.342 | 62.024 |
| wide | 9766 | 134, 96, 9 | 1196, 1132, 1169 | 1.632 | 58.056 |
| square | 26603 | 184, 98, 7 | 3187, 2689, 3200 | 0.248 | 18.895 |

All 18 stable holds had zero progress and all six workers stopped
computing on signal expiry. Pooled partial rates were 0.232, 1.577
and 1.291 TMAC/s for square, wide and compact. Resume rates were
18.666, 57.983 and 63.163 respectively. The compact path led during
the short full grants. Wide led during partial grants.

A separate compact-only ABBA screen compared the same executable to
a temporary variant permitting eight series of journal coverage at once
while still admitting one attempt at a time. The ordinary and extended
windows yielded 62.188 and 60.073 TMAC/s on resume, 1.449 and 1.405
on partial grants. Keep the ordinary single-series policy. The temporary
variant is excluded from the package.

## Contention on the release build

The Windows release executable SHA-256 is
`a134b3653ee90fbe7732d1f06846a8a9487c12721840817796d8460137003c15`. The worker passed 25 Linux and 15 Windows
CTest cases across the host builds, 125 selected Python tests, 19 local
protocol scenarios and 15 recovery scenarios. The independent official
verifier checked all 45 CPU replay submissions. The host engine test
withdraws a permit on the first compact callback and requires an explicit
new permit before the second. It opens separate copies of the interrupted
and clean journal snapshots and checks the next seed and index in each.

The GPU [rollover check](compact-occupancy.md) accepted 66 independent
proofs each for compact and wide standalone batches. The following
controlled check accepted both 1536 × 5120 proofs, one on either side
of a release request. The 1024² and wide checks each passed two more.
Use fresh capture folders and the pinned offline checker.

```sh
python -IB tools/test_miner_loopback.py --miner "$EXE" --backend cuda --device 0 --compact --reclaim --capture-dir "$FRESH"
python3 -IB tools/test_miner_loopback.py --verify-dir "$COPY" --rows 1536 --cols 5120 --reference "$CHECKER"
```

Use [the paired decoder procedure](dynamic-duty.md#reproducing-the-paired-decoder-run)
with this script in a scratch directory. The working directory must
be the package containing neuro-miner.exe. Supply the executable digest
and the absolute package directory as the two arguments. Keep the
external job timeout at 125 s. The only model is the synthetic PyTorch
2.12.0+cu130 eight-layer FP16 decoder. Its tensors are generated locally.

```python
from pathlib import Path
import hashlib, json, sys
from types import SimpleNamespace
import torch

exe = Path.cwd() / "neuro-miner.exe"
assert hashlib.sha256(exe.read_bytes()).hexdigest() == sys.argv[1]
sys.path.insert(0, str(Path(sys.argv[2]) / "tools"))
import bench_inference as bench
from inference_control import Policy

deadline = bench.CLOCK() + 106
torch.cuda.set_device(0)
args = SimpleNamespace(batch=2, device=0, prompt=1024, decode=256,
                       gap_ms=1050, cols=1024, seconds=14, miner=exe)
limits = None
print("torch", torch.__version__, torch.cuda.get_device_name(0))
with torch.inference_mode():
    step = bench.build_step(torch, args)
    for _ in range(2):
        step(0)
        for t in range(args.prompt, args.prompt + 32):
            step(t)
    for panel in ("off", "square", "compact", "compact", "square", "off"):
        if panel == "off":
            row = bench.measure(args, torch, step, bench.CLOCK() + args.seconds)
            if limits is None:
                limits = dict(ttft_ms=row["ttft_ms"]["p95"] * 1.25, itl_ms=row["itl_ms"]["mean"] * 1.12)
                print("limits", limits)
        else:
            row = bench.alongside(args, torch, step, Policy(**limits), deadline, compact=panel=="compact")
            assert not row["control"]["ttl_exceeded"]
        r = (panel, row["ttft_ms"]["n"],row["ttft_ms"]["p50"],row["ttft_ms"]["p95"],
             row["itl_ms"]["mean"], row["itl_ms"]["p95"], row["decode_tok_s"], row["idle_seconds"],
             row.get("miner", {}).get("th_s"), row.get("control", {}).get("max_gap_ms"))
        print(json.dumps(r,allow_nan=False),flush=True)
```

| Panel | Prefills | TTFT p50 ms | TTFT p95 ms | ITL mean ms | ITL p95 ms | Decode tok/s | Idle s | Miner TMAC/s | Longest control gap ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| off | 14 | 5.985 | 7.575 | 2.793 | 5.290 | 716.1 | 4.202 | — | — |
| square | 15 | 6.243 | 7.824 | 2.441 | 4.940 | 819.2 | 4.527 | 4.351 | 67.6 |
| compact | 15 | 6.024 | 9.118 | 2.321 | 4.376 | 861.6 | 4.981 | 15.462 | 68.3 |
| compact | 12 | 6.633 | 9.129 | 3.573 | 6.801 | 559.8 | 3.151 | 7.729 | 70.7 |
| square | 12 | 6.554 | 7.129 | 3.687 | 7.233 | 542.5 | 3.151 | 2.348 | 74.7 |
| off | 13 | 5.985 | 9.259 | 3.144 | 5.794 | 636.1 | 4.201 | — | — |

All four workers exited normally and no control interval exceeded TTL.
The guards were 9.468 ms TTFT and 3.128 ms ITL, set once from the first
baseline. GPU work includes idle gaps. Compact achieved 3.55× and 3.29×
the adjacent square worker rates. The corresponding first-token p95
rose from 7.824 to 9.118 ms and from 7.129 to 9.129 ms. The two
off baselines also differed substantially. Samples are short and the
idle time varied with decoder speed. These ratios cannot predict
production vLLM throughput or the effect on a particular request.

The [physical vLLM and multi-GPU window](fleet-window.md) used the
original square path. The new mode has only been exercised on one
physical GPU, with separate CPU fleet-launcher fixtures. The existing
[SRBMiner comparison](queue-delivery.md#srbminer-and-test18-on-the-same-laptop)
used a standalone batch worker. Its share-rate deficit is still open.

## Packaged worker verification

The Windows package `v0.4.0-test.20-e10a2fc` is built from
`e10a2fc8827132c7a3f14396a82c450b561ae204`. All 29 SHA-256 manifest entries matched before
and after use. The executable digest is given above. The new launcher
itself has SHA-256
`6ba4433ab4a2610dc25c5fbf14c6a4856cf20274be65f0a2a880f4a03eeabb6a`.

Use an isolated LOCALAPPDATA directory for the process tree, with a
temporary `neuro-miner/miner.local.json` pointing to the loopback
fixture in `tools/test_miner_loopback.py`. Set NEURO_MAX_ATTEMPTS to
2 and NEURO_MAX_SECONDS to 24. Invoke `start-inference-compact.bat`
through cmd.exe. Use the fixture's serve function with 5120 columns,
1536 rows and the temporary `neuro-miner/gpu.state` path. Its hold
after the first ACK requests release, but the batch file does not
enable cold release. The receipt times were 185.628 and 822.564 ms.
Two distinct commitments and both full proofs passed the independent
checker. The profile was unchanged. The worker created only its
suffixed journal and exited cleanly.

Repeat the grant replay above with the package executable and tools.

| Panel | Total attempts | Partial attempts | Resume attempts | Partial TMAC/s | Resume TMAC/s |
|---|---:|---|---|---:|---:|
| square | 27875 | 185, 103, 9 | 3186, 3211, 3101 | 0.254 | 19.704 |
| wide | 8857 | 132, 76, 8 | 1112, 1193, 1169 | 1.465 | 57.621 |
| compact | 11899 | 119, 82, 7 | 1367, 1352, 1374 | 1.328 | 63.649 |
| compact | 11469 | 105, 84, 8 | 1414, 1290, 1322 | 1.255 | 62.394 |
| wide | 8698 | 136, 65, 9 | 1043, 1128, 1164 | 1.440 | 57.197 |
| square | 26250 | 148, 108, 3 | 2972, 2528, 2696 | 0.222 | 17.470 |

No work was counted in any of the 18 stable holds. Each hold was
followed by partial progress and a return to full duty in the same
worker. All six workers stopped computing on permit expiry. Pooled
resume rates were 18.602, 57.412 and 63.020 TMAC/s for square, wide
and compact. The respective partial rates were 0.238, 1.452 and 1.291.
Wide led during partial duty.

### Live delivery and holds on Kryptex EU

One supervised 118-second process used the ordinary private profile
on the dedicated laptop GPU. Pass
`--compact --inference-state FILE --progress` with a fresh private
state file. Use the packaged controller's `Writer` in a temporary
directory, updating every 50 ms. Measure scheduled
time from the launch supervisor's monotonic clock. Start with a pause
for one second, grant 1000 until 36 s, pause until 39 s, grant 100 until
43 s, then restore 1000. These inputs deliberately exercise transitions
on an otherwise free device. No model or shared controller was present.

For each period below use the first and last progress samples strictly
inside the window. Require every observed grant to match. One complete
compact attempt contributes 32,212,254,720 MACs. The configured
100/1000 is a test stimulus. It does not set a static allocation in
the controller.

| Window s | Grant per 1000 | Sampled s | Attempts | TMAC/s |
|---|---:|---:|---:|---:|
| 10–35 | 1000 | 24.90973 | 46,702 | 60.393 |
| 36.3–38.9 | 0 | 2.49861 | 0 | 0 |
| 39.3–42.9 | 100 | 3.51582 | 313 | 2.868 |
| 44–116 | 1000 | 71.90463 | 126,994 | 56.892 |

The process completed 196,408 attempts and 12,067,307,520 tiles
across three jobs. One solution was found, submitted and accepted
with zero rejections, stale shares or unknown outcomes. The supervisor
reported a clean exit and restoration of the earlier stopped state.
This verifies pool delivery and resumed activity. Neither a return to
the exact same arithmetic rate nor a sustained public share rate can
be inferred from one run.
