# Inference First measurements, 2026-12-17

The Windows 0.3.0 test package was built for SM120. See [running the
controller](miner.md#inference-first) and [the measured reduction change](fullk-kernel.md).
The CUDA miner computed 1024² attempts against local jobs for these contention
tests. A synthetic hard target suppresses submissions, so rates are local
Pearl work in TH/s. A separate loopback test captured two candidate proofs
with a context release between them. The separately built upstream verifier
accepted both. That exercise makes no claim about pool credit.

## RTX 5090 with Qwen through SGLang

One existing model instance served the same synthetic chat request through
its normal authenticated streaming API. The controller scraped SGLang every
60 ms. The owner’s usual miner was stopped for each paired trial and restored
after it. Each sequence used one warmup, four baseline calls and four calls
with NEURO. Every measured response contained 240 tokens. Calls were spaced
by 3.9 s after the preceding response. Temperature was left unmanaged, phase
order was fixed and the two memory modes ran at different times.

| Trial | Median time to first nonempty SSE fragment, ms | Median first-to-last fragment span, ms |
| --- | ---: | ---: |
| Baseline for resident mode | 454.5 | 1271.7 |
| Resident mode | 421.0 | 1264.1 |
| Baseline for optional context release | 452.1 | 1277.3 |
| Context release enabled | 458.3 | 1265.9 |

These small samples do not demonstrate a speedup or a tail latency guarantee.
The service grouped tokens into 69 nonempty fragments. Neither true per-token
latency nor internal prefill time can be recovered from those timestamps.
Two preliminary runs ended early on a metrics read failure and a Windows
observer racing atomic file replacement. Both restored the normal miner.
The separate observer now retries transient file opens. They are excluded
from the table.

The final resident run showed full grants before all four requests and
zero grants by the end of each response. Full grants returned after each
gap. The controller was then stopped for about one second and restarted.
The miner completed 65,792 attempts in the whole 29.94 s window including
all holds, about 9.44 TH/s. A rolling active sample was 26.33 TH/s.
Whole-device memory was 29,038 MiB before the worker and 29,488 MiB with
work. It was still 29,483 MiB with a stale controller. In a separate cold
release trial, usage fell from 29,761 to 29,314 MiB before recovering.
The device totals include CUDA context, driver and unrelated allocations.
A 1024² mining job has about 13.16 MiB of explicit resident buffers.
The host retains recovery copies. A new series or eviction can require full
matrix uploads. An ordinary consecutive attempt updates one 4096-byte row.

SGLang here supplied request, queue, KV and token counters without a suitable
ITL distribution. The safe policy stopped work during generation. It did
not try to guess spare SM capacity from utilization. No model container,
clock, power, proxy or scheduler settings were changed.

## RTX 5080 Laptop

Windows, PyTorch 2.12.0+cu130, eight layers of FP16 SDPA, batch two, prompt
1024, 256 decode steps, 1050 ms between groups of three requests. The command
below requires the Windows GPU lease and a CUDA miner.

```text
python -I -B tools/bench_inference.py --miner PATH --seconds 14 --gap-ms 1050 --decode 256 --protected-first --repeat-baseline
```

| Phase in order | Decode tok/s | p95 step, ms | p95 first token, ms | Local miner TH/s including holds |
| --- | ---: | ---: | ---: | ---: |
| Baseline | 820.36 | 3.866 | 9.016 | – |
| Feedback using synchronized decoder timings | 780.12 | 4.335 | 8.844 | 2.93 |
| Ungated | 538.69 | 7.076 | 9.049 | 10.76 |
| Baseline repeated | 688.69 | 5.394 | 10.211 | – |

This development run preceded the resident default. The baseline drift
is substantial. Continuous runs could slow down even with very few attempts,
so the controller backs off after a latency breach. The tool measures a
synthetic decoder. Do not extrapolate its rates to an LLM server.

An additional release check used a real GPU worker under the fleet launcher
and a synthetic vLLM metrics endpoint. With a 10 ms budget and reported 6 ms
intervals the controller increased partial duty. Reported 22 ms intervals and
an HTTP 503 each forced zero. Healthy idle restored 1000/1000. Multi-process
shutdown and per-device state paths were tested with child fixtures. No
physical multi-GPU contention or live vLLM deployment was tested.

## Packaged standalone regression check

Windows binaries A (9c64f3f) and B (0472a95) ran in order B A A B on the
same laptop. Each process used a new local loopback job and fresh journal,
an identical target of one, no controller and a 30 s limit.

| Version | Completed attempts per 30 s | Median TH/s |
| --- | --- | ---: |
| 0.2.0-test.2 | 96,487 and 100,884 | 14.13 |
| 0.3.0-test.1 | 100,736 and 104,997 | 14.73 |

The median rose 4.24% in this set. A prior 12 s kernel comparison showed
a small loss and its 30 s counterpart gained 5%. Two trials per release
are insufficient to claim a constant improvement. The protected release
also retains an independent standalone launcher.

Release binary SHA-256
`5272caec3747e4f6bdfc06247c229f649daa875a412943f7b6be38188ae1cc7b`.
All 18 files listed in the Windows SHA256SUMS.txt were checked.
Testing included 24 Linux native tests with OpenSSL, 23 without it, six
Windows host tests and 48 Python tests of the controllers and supervisor.
The CPU loopback and recovery suites passed 19 and 15 scenarios respectively
with independent checks of 23 and 22 submitted proofs.

## 0.4.0-test.9 profile selection

The Windows package `v0.4.0-test.9-642a556` contains the same worker as
[test.8](compact-panel.md), plus fleet options for dedicated and shared
GPUs. The installer-free package has 26 checksum entries. All passed,
including a comparison of the packaged scripts, instructions and sample
profile with source. One physical GPU ran the packaged supervisor and
worker on three local jobs with a synthetic 1024² CUDA profile. Each
completed two unique solutions. The offline checker verified all six.
The profile stayed intact and the journal filenames were checked.

| Options after selecting GPU 0 | Journal suffix | Receipts |
|---|---|---:|
| `--standalone --compact --batch` | .compact1536.gpu0 | 2 |
| `--standalone --wide --batch` | .wide8192.gpu0 | 2 |
| `--state STATE --wide` | .wide8192.gpu0 | 2 |

The controlled run revoked and restored the grant between receipts.
The default retained its context. The physical [four-GPU trial](fleet-window.md)
used earlier workers with 1024² panels. The new options have only been
exercised on one physical GPU and in local multi-process fixtures.

### Paired synthetic decoder tests

The test.8 and test.9 packages share the decoder harness and worker.
Each run used a fresh synthetic v3 job with target one. Each phase lasted
14 s. The order was baseline, adaptive, unrestricted and a second baseline.
Both miner modes use one scan per attempt. The protected worker can stop
between attempts. No batch mode was involved.

```sh
for cols in 8192 1024 1024 8192
do
  python -I -B tools/bench_inference.py --miner "$MINER" --cols "$cols" --seconds 14 --gap-ms 1050 --decode 256 --protected-first --repeat-baseline
done
```

| Columns | Baseline tok/s | Adaptive tok/s | Unrestricted tok/s | Last baseline tok/s | Adaptive local TH/s | Adaptive p95 first / step ms |
|---:|---:|---:|---:|---:|---:|---:|
| 8192 | 813.4 | 724.9 | 373.0 | 504.9 | 9.67 | 9.66 / 5.33 |
| 1024 | 642.4 | 551.1 | 375.9 | 598.5 | 2.33 | 8.26 / 7.63 |
| 1024 | 710.4 | 615.7 | 413.1 | 559.7 | 2.66 | 9.15 / 8.19 |
| 8192 | 770.9 | 894.0 | 382.0 | 750.6 | 13.50 | 9.57 / 3.89 |

All protected runs improved decode rate over the corresponding unrestricted
run. Baseline drift was substantial, even without the miner. The wider
worker completed more work during the test, with most permits falling in
deliberate idle intervals. It had 4.2–5.3 s of idle time compared with
3.2–3.9 s for the narrower one. The first wide trial gave zero duty
during decode. These are aggregate local rates including holds. They
do not establish sustained residual capacity or a latency guarantee
on vLLM. Keep the wide option opt-in. The [numeric reports](paired-decoder-results.json)
include both baseline passes, limits, actual job durations, tile counts,
and requested duty by phase.
