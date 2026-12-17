# Paired vLLM and Pearl measurements

The Linux harness tools/bench_fleet_window.py runs in an exclusive test
window under an unprivileged user. It never changes an inference service.
The caller owns the GPU lease, the existing miner restoration path, and the
inference request budget. Run the entire group under a bounded supervisor
that reaps child processes before returning the GPU to another miner.

Call run_window(root, exe, devices, request, available, metrics). Use a new
directory, an absolute path to the CUDA miner, distinct physical ordinals,
and a loopback vLLM Prometheus URL. Record the mapping of ordinals to
physical cards before starting. Use the same time namespace on one host.

* available(n) must raise on lost ownership or new client traffic.
  n is the maximum number of requests this trial can have in flight.
  The caller also checks for other clients during the requests. Server
  gauges by themselves cannot distinguish a different client's workload.
* request(i) sends a bounded group of synthetic requests to the authorized
  endpoint. Return a list of run_once results from bench_vllm_residual.py.
  Use concurrent streams for indices 3 and 6. Never forward a user prompt.
  On gateways with close-delimited forwarding, use wait_eof=True so the
  client waits for upstream completion even after the final SSE event.
* For example, use the following batches and the same model, temperature
  zero, a new ten-digit prompt index per stream and a 14-second timeout.

| Batch | Concurrent streams | Max tokens per stream | State |
|---:|---:|---:|---|
| 0 | 1 | 64 | Warm-up |
| 1, 2 | 1 | 288 | Baseline |
| 3 | 2 | 192 | Baseline |
| 4, 5 | 1 | 288 | Controlled |
| 6 | 2 | 192 | Controlled |
| 7 | 1 | 288 | Post-check |

The worker profile uses one CPU-verifiable v3 loopback job with target
2^214 on each GPU. No account is needed. A single resident process per GPU
goes through warm-up, all devices, two alternating groups, global hold,
resume, the measured requests and a final return. The standalone state
and missing controller states are invalid in the controlled samples. The
first 200 ms of each manual phase are excluded from steady-state rates.

Before each request this harness explicitly signals arrival. During
the request the ordinary policy uses actual scheduler and latency samples.
An outstanding stream prevents an idle grant between scrapes. By default
the ITL budget is 112% of the observed single-stream baseline median from
the server histograms, with 125% of the largest measured TTFT as the first
token guard. The duty is dynamic. Missing server ITL means no decode probe.
These are experimental latency budgets. They are distinct from a service
SLO and from a fixed GPU allocation. Clients without the explicit arrival
signal can have a longer reaction time.

Check result.json for finished and measurement_valid, per-GPU zero and
positive work in the appropriate phases, control coverage, errors and
actual overlap. Use total per-request elapsed time, token usage, TTFT and
first-to-last payload spans. An SSE event can contain multiple tokens.
For concurrent batches divide the sum of tokens by the union wall span
from the earliest request start to the latest completion. Never sum
mining counters twice for overlapping request intervals.

```sh
python3 -IB tools/verify_fleet_window.py --root "$CAPTURE" --reference "$PINNED_CHECKER"
```

The independent command checks each submitted proof with the official
upstream verifier at compact 0x1b400000, including uniqueness of A roots
across devices. Inspect verified and with_progress for each controlled
stream. A receipt timestamp marks arrival at the local peer. It cannot
establish precisely when a single kernel started. These receipts are
separate from any public pool acceptance evidence.

## Real four-GPU evidence, 17 December 2026

Three complete runs used a Linux x86-64 VM, four physical RTX PRO 6000
Blackwell Workstation Edition cards with 96 GB each, a resident DeepSeek
V4.1 Flash 1017 model on vLLM MoET r21 TP4 and four CUDA 13.0 SM120
NEURO workers. The server worker binary was built from the 3ce5b31
kernel with default 1024² panels. Its SHA-256 was
eef8b8fae06c59b8f4fe503bbf95ba0571acd867c25dc960f2578d73881f74ea.
The separate 8192 Windows tests use another kernel. No model changes
or restarts occurred. The incumbent miner ran again after each test.
Each worker retained its CUDA context across holds and occupied about
568 MiB including the driver context.

Use [the per-request results](paired-fleet-results.json) to inspect raw
counts, overlap, server thresholds and client-side estimates. The three
completed runs are numbered after earlier aborted checks. A preliminary
run failed while recording a post-check after closing the state writers.
That run is excluded. The harness now clears the closed writers, and its
mock detects use outside the ownership lifetime.

| Run | Streams | Max tokens each | TTFT ms, off → on | Estimated ITL ms, off → on | Aggregate tok/s, off → on |
|---|---:|---:|---:|---:|---:|
| 8 | 1 | 512 | 199.6 → 439.1 | 4.83 → 5.64 | 192.0 → 154.2 |
| 8 | 2 | 384 | 236.6 → 282.7 | 4.60 → 4.66 | 374.4 → 368.4 |
| 9 | 1 | 768 | 185.7 → 434.0 | 3.15 → 5.64 | 295.5 → 161.3 |
| 9 | 2 | 512 | 266.5 → 653.4 | 4.52 → 5.18 | 388.9 → 309.0 |
| 10 | 1 | 768 | 352.1 → 421.6 | 4.99 → 4.83 | 183.6 → 186.3 |
| 10 | 2 | 512 | 664.9 → 645.3 | 5.20 → 5.40 | 305.0 → 293.1 |

Each row uses medians of two observations for TTFT and ITL, plus the
sum of tokens divided by total batch wall time. All 30 streams including
warm-ups and post-checks completed successfully. These samples are too
small for a latency guarantee. For runs 9 and 10 the controlled prompts
repeated baseline IDs exactly, with one-second gaps. Run 10 waited an
additional nine seconds before baseline, matching the intervening GPU
exercises. The second single-stream baseline in run 10 already took
448 ms to first token before starting NEURO. Post-checks after terminating
all workers took 414–476 ms. Attribution remains uncertain.

| Run | All TH/s | Even only | Odd only | Global hold | Resume | Last | Verified |
|---|---:|---:|---:|---:|---:|---:|---:|
| 8 | 50.80 | 30.68 | 30.75 | 0 | 55.78 | 60.57 | 114 |
| 9 | 56.27 | 29.03 | 23.72 | 0 | 47.92 | 52.12 | 115 |
| 10 | 45.01 | 31.35 | 26.81 | 0 | 58.01 | 56.90 | 112 |

Every requested GPU advanced, every held GPU stopped advancing and the
same processes resumed. All 341 local proofs verified with no repeated A
roots within each run. Run 8 included one verified receipt during a
single stream. Its exact 50 ms interval had no counter increment, so it
cannot independently locate the kernel. Counters advanced elsewhere in
that stream. No public shares were submitted by this test.

Since run 9 a TTFT breach reported on the prefill scrape also suppresses
early decode probes. Run 9 ceded all four GPUs during all four controlled
streams. In run 10 the controller adjusted grants between 0 and 118
permille. Completed work in the two single-stream windows was 0.525
and 0.361 TH/s across the four GPUs. Under concurrent demand it fell
to 0.014 and 0.026 TH/s in overlapping windows. Sustained residual
throughput is small. This is a feasibility demonstration with material
latency risk. Production co-location remains unqualified.
