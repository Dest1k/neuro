# Controlled single-attempt submission, 2026-12-17

On the leased Windows RTX 5080 Laptop, driver 617.14, compare a single
compact worker at a constant 1000‰ heartbeat. One job, four 16 s launches
with 4 s warmup, off/on/on/off. No inference and no pool. Source base
`5ed2204` plus the NSTEP2 changes. The [observations](host-submission-windows.json)
contain the binary hash, completed counts, power samples summarized by
window and all timing groups.

```sh
python -IB tools/bench_panel_rate.py --miner "$EXE" --compact --controlled --seconds 16 --warmup 4
python -IB tools/bench_panel_rate.py --miner "$EXE" --compact --controlled --seconds 16 --warmup 4 --attempt-timing
```

NSTEP2 appends five host durations in nanoseconds to each NSTEP1 row.
The decoder still accepts a complete NSTEP1 report. It rejects mixed
versions and host subintervals that exceed their parent. It keeps CUDA
event intervals separate. The first 256 attempts are omitted, then one
attempt in 61 includes stream events. The following means use only ordinary
misses with **no** CUDA events and no seed rollover.

| Host interval in µs | First diagnostic run | Second |
|---|---:|---:|
| Count | 27,639 | 26,943 |
| Final permit check | 39.96 | 45.11 |
| Of which NIF1 file read | 39.35 | 44.42 |
| Callback | 459.10 | 464.81 |
| Upload, noise and multiply submission | 15.69 | 17.73 |
| Index clear and scan submission | 3.69 | 4.16 |
| Pageable four-byte result call | 434.73 | 437.40 |
| Existing stream sync | 2.32 | 2.53 |

The copy call waits for previous GPU work. Its wall time is not the
transfer cost. Replacing the destination alone [already lost](controlled-profile.md).
The [older CUDA graph](attempt-search.md) took 6.13% more compute time.
At most 19–22 µs of measured submission, some overlapped, is addressable
by a graph on this path. First test the larger, mostly serial file cost.
Never remove final admission or carry a stale grant across replacement.

Rates with diagnostics off/on were 57.913/57.814 TMAC/s and about
1.406/1.406 J/TMAC over the full sensor spans. NVML board power was
integrated by trapezoids at approximately 200 ms. The raw event masks
are retained. Clock variation between launches exceeds this rate
difference. No speed gain is claimed.

A separate 32 s local controlled run used header suffix 24300 and the
[proof comparison](controlled-profile.md) target. All 31 in-window
solutions verified independently. The 33 total worker ACKs include the
shutdown tail. Hit means were 9.02 ms postcheck, 1.37 ms finish and
13.60 ms to next submission. No new stream synchronization was added.
