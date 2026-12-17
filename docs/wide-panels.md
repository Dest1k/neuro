# Pearl v3 wide CUDA panels

The default remains 1024 × 1024. With CUDA, select rows 1024 and cols 2048
or 4096 in the local profile. Each width uses a single committed Bt matrix.
Every tile still covers 8 × 16 × 4096 MACs. A proof still opens just the
selected rows and columns. Journal identity includes the panel dimensions.
The CLI rejects these widths on the CPU backend.

On a single RTX 5080 Laptop GPU on Windows, CUDA 13.2, the pre-pipeline
kernel and synthetic v3 zero-B job gave these results. The same worker and
clock settings were used, with one process at a time. Six 15 s windows ran
in the order 1, 2, 4, 4, 2, 1. Dividing by the configured window includes
startup and allows some end-of-window scheduling error (50 ms polling).

| Columns | Completed attempts per 15 s | Median TH/s |
|---:|---|---:|
| 1024 | 53289, 56001 | 15.647 |
| 2048 | 39814, 39520 | 22.716 |
| 4096 | 26041, 25323 | 29.414 |

These values count completed MACs on the loopback job with a target of one.
No power measurements or live shares are implied. At each wider setting
two distinct CUDA proofs were captured in a separate low difficulty test.
All four passed the pinned upstream proof checker on Linux
(0dbdb2ffd8b81193a5079bb67a59aecc10ad501c). The 4096 case also exercised
explicit context release and subsequent resumption.

```sh
python tools/test_miner_loopback.py --miner "$MINER" --backend cuda --cols 4096 --capture-dir "$NEW_DIR" --reclaim
python tools/test_miner_loopback.py --verify-dir "$NEW_DIR" --cols 4096 --reference "$CHECKER"
```

For unattended instrumentation, --progress replaces the console display with
NPROG1 records every 50 ms, then the ordinary final counters. Fields are
steady-clock nanoseconds, cumulative completed tiles, and observed gate duty
in permille. -1 indicates missing fresh control and -2 is standalone mode.
Drain stdout continuously. On Linux, compare CLOCK_MONOTONIC timestamps only
within the same host and time namespace. The streaming measurement utility
tools/bench_vllm_residual.py counts completed work strictly between the first
and last token-bearing events. It reports token intervals estimated from
usage separately from measured SSE chunk gaps.
