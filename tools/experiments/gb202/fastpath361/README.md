# FASTPATH361 and FRAMECOPY362 · isolated CPU measurements

The production gate is unchanged. The test links the actual
`write_progress_sample` from `native/host/inference_gate.cpp` (SHA-256
`41b6c0eb7898761097548d25fbc55bbff0c7523fabadac0bf92dc49539ea47f6`).
GNU ld wraps the libstdc++ steady clock in the test binary to inject identical
timestamps for both writers. The candidate uses the same sampling order under
its own uncontended mutex. The sink is a preallocated memory buffer.

Run from the repository root with GCC 15.2 on Linux.

```sh
d=tools/experiments/gb202/fastpath361
g++ -std=c++17 -O3 -Inative/include -pthread "$d/test.cpp" native/host/inference_gate.cpp \
    -Wl,--wrap=_ZNSt6chrono3_V212steady_clock3nowEv -o "$d/.bench"
"$d/.bench" --bench
```

All 17,820 output comparisons passed, including signed limits, unsigned maximum,
padding, alignment, grouping locale, LF, flush, short writes, sync failure,
exceptions and a failed stream. Frame copies passed for binary lengths 1–99
and 4,950 overlapping suffixes. Empty and oversized inputs clear the value.
The same tests passed under `-O1 -fsanitize=address,undefined -fno-sanitize-recover=all`
without `--bench`.

One warm-up round preceded eight alternating AB/BA rounds. Each round timed
50,000 writes and 1,000,000 owning copies per variant and length. Values are
median thread CPU ns per operation. The last column gives the range of paired
savings. Positive values favor the candidate.

| Operation | Baseline | Candidate | Paired savings |
|---|---:|---:|---:|
| Progress with steady clock | 5843.03 | 5527.88 | 31.99 to 431.01 |
| Progress with fixed timestamp | 94.79 | 53.38 | 23.29 to 50.55 |
| Copy 15 bytes | 1.39 | 1.62 | −0.42 to 0.30 |
| Copy 42 bytes | 9.09 | 1.40 | 6.65 to 8.71 |
| Copy 99 bytes | 6.43 | 2.34 | 2.74 to 5.71 |

An earlier eight-round run with 150,000 writes per variant and the real clock
gave paired savings from −416.70 to 515.31 ns. The live-clock difference is
too variable to attribute to formatting. Fixed-clock savings apply per progress
line only. The copy test excludes pipe reads, parsing and acknowledgement.
These tests establish no gain in GPU throughput, yield time or accepted work.

## CHECKPOINT363 · rejected shortcut

The empty-checkpoint proposal in `step.hpp` drops one current-job check.
`checkpoint.cpp` models a replacement immediately after the first mutex
unlock. The existing code observes cancellation on the second check. The
candidate continues to preparation. Later checks still matter, but the
change loses an observable cancellation point. Leave it out of the executor.
The test also covers callbacks that replace a job or throw.

```sh
g++ -std=c++17 -O2 "$d/checkpoint.cpp" -o "$d/.checkpoint"
"$d/.checkpoint"
```
