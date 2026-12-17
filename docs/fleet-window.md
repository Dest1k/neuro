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
