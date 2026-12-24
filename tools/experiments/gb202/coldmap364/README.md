# COLDMAP364 · what a first preparation costs under HOLD

The original single-thread C++17 collector is preserved byte for byte
(SHA-256 `62b873d5a5b144b3ec38b2f38de463f9ea5fa0fbeb903cbfd78d5562d4433a3c`).
It records six ordered monotonic timestamps and disjoint service intervals
between marks 1 and 2. Invalid or incomplete input leaves the destination
unchanged. This assignment of an array is for a single thread and provides
no inter-thread publication guarantee. The collector does no I/O, allocation
or clock reads. The worker and its admission rules are unchanged.

`check.cpp` ran with UBSan, testing partial output, invalid calls, boundary
equality, overlapping intervals, reversed time, repeated finish, full signed
range and 256 service masks. Counts and durations agreed.

## Local experiment on 24 December

`hold.cpp` calls the actual CPU `prepare_zero_b` and the synchronous decode359
`InferenceGate::service_control` on a private NIF1 pipe with no positive duty.
The first fixture incorrectly began with a warm HOLD. The gate rejected it.
The fixture now starts with trim HOLD and verifies the first drain before warm
HOLD. It verifies the drain, state and zero tile count for every sample.
One process prepares eight synthetic 1536 × 5120 jobs with two indices each.
Only preparation is timed. The unobserved stages are collapsed in this test
and excluded from reports. No pool, GPU, working inference or live jobs.

The [calibrated run](hold-local.csv) gave the following elapsed times.
Each column uses its own median where there are multiple observations.

| Stage | Samples | Service calls per preparation | Preparation including service | Sum of service brackets |
|---|---:|---:|---:|---:|
| First job, index 0 | 1 | 200 | 85.619 ms | 3.059 ms |
| Further new jobs, index 0 | 7 | 120 | 19.866 ms | 1.252 ms |
| Same job, index 1 | 8 | 2 | 43.600 µs | 17.250 µs |

Each bracket includes clock overhead. Two consecutive steady clock samples
had a median separation of 4.300 µs across 1,001 pairs on this host.
The maximum single bracket on one index-1 sample reached 111.2 µs.
In the [first successful run](hold-first.csv) without clock calibration
the corresponding median index-1 totals were 53.501 µs and 21.501 µs.
The reader may return from its cached poll or refresh the pipe. A callback
count cannot establish a system call count. No new control frame was issued
during preparation. Whole intervals include instrumentation and scheduling.
Keep all control checks. Measure blocks with sparse timestamps before
attributing any loss to the gate. These CPU results cannot explain a
specific GPU rate difference or establish a safe overlap window.

## Mapping the six boundaries

The initial interval can include ticket checks and alignment between ledger
claim and reserve. The second includes CPU preparation outside the measured
service calls. Panel construction and a fresh HOLD check precede NPREP1.
The NPREP1 timestamp precedes event delivery, the external wait and final
admission. To distinguish admission from callback entry, use the additional
submit timestamp in NDRAIN2. Admission through completion includes host
work. Proving overlap requires separate device evidence. A cancelled attempt
must never be completed with invented timestamps.

## Reproduce

From the repository root with GCC 15.2 on Linux and a CPU proof build
configured with `decode359/once359.cmake`, `NEURO_PIPE_WAKE=ON`,
`NEURO_PIPE_RECHECK=ON` and CUDA disabled, use the corresponding build
directory for `b`.

```sh
d=tools/experiments/gb202/coldmap364
b=build/once359host
scratch=$(mktemp -d)
g++ -std=c++17 -O1 -Wall -Wextra -Werror -pedantic -fsanitize=undefined \
    -fno-sanitize-recover=all "$d/check.cpp" -o "$scratch/check"
"$scratch/check"
g++ -std=c++17 -O3 -Wall -Wextra -pthread -Inative/include -DNEURO_DECODE_ONCE=1 \
    "$d/hold.cpp" "$b/libneuro_miner_engine.a" "$b/libneuro_pearl_input.a" \
    "$b/libneuro_pearl_donor.a" "$b/libneuro_blake3.a" -o "$scratch/hold"
"$scratch/hold"
```
