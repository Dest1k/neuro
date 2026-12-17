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
