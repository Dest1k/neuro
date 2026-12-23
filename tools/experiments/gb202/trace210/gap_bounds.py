# SPDX-License-Identifier: MIT
"""Counterfactual bounds for a fixed restart delay on partial registry traces."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from partial_gateway import idle_ranges, partial_gateway


def slices(rows):
    """Return guaranteed and possible zero-depth spans in one counter epoch."""
    rows = list(rows)
    sure = idle_ranges(rows)
    if len(rows) < 2:
        raise ValueError("two readings required")
    possible = []
    for p, q in zip(rows, rows[1:]):
        if p[1] > q[3] - p[3]:  # At least one request survived the interval.
            continue
        # A nonzero reading forces another restart even when both adjoining
        # intervals could contain idle time. Never join across that reading.
        if p[1] == 0 and possible and possible[-1][1] == p[0]:
            possible[-1] = (possible[-1][0], q[0])
        else:
            possible.append((p[0], q[0]))
    return sure, possible


def useful_bounds(traces, restart_ns):
    """No carry across observation holes. A cold start after every demand.

    For the lower bound assume even a left-censored idle span starts cold.
    For the upper bound allow an already warm worker at a zero-depth left edge.
    """
    if type(restart_ns) is not int or restart_ns < 0:
        raise ValueError("expected nonnegative integer restart_ns")
    windows = [dict(gateway_samples=list(rows), freeze_observations=[]) for rows in traces]
    # Check independent epochs, counter conservation and disjoint time coverage.
    stats = partial_gateway(windows)
    if not windows:
        raise ValueError("missing observation windows")
    low = high = 0
    for window in windows:
        rows = window["gateway_samples"]
        sure, possible = slices(rows)
        left, active, *_ = rows[0]
        low += sum(max(0, b - a - restart_ns) for a, b in sure)
        high += sum(max(0, b - a - (0 if a == left and active == 0 else restart_ns))
                    for a, b in possible)
    return dict(observed_ns=stats["gateway_span_ns"], idle_min_ns=stats["idle_ns"],
                idle_max_ns=stats["idle_upper_ns"], useful_min_ns=low, useful_max_ns=high)


def registry(states):
    """Extract only the necessary counters from local pre-window readings."""
    rows = [sample[1][1] for sample in states]
    if (not rows or len({(r["revision"], r["unknown"]) for r in rows}) != 1
            or not all(r["open"] is True and r["pending"] == 0 for r in rows)):
        raise ValueError("cannot establish one open registry epoch")
    return [(g["at"], g["active"], g["admitted"], g["completed"]) for g in rows]


if __name__ == "__main__":
    from sample_audit import _read
    base = Path(sys.argv[1])
    traces = []
    for name, pin in (
        ("quiet", "21fd03a341e0412d6e9fa2d4d5029509dba656885c4be436b702b30669a9a617"),
        ("stable", "3ca10b99bcf49aa0a594d223647edd98ec2c66256fd498f202d1721e9ee437d0"),
    ):
        trace = registry(_read(base / (name + "-b40.json"), pin)["data"]["states"])
        traces.append(trace)
        print(name, len(trace), useful_bounds([trace], 0))
    for ms in (0, 300, 1000, 3000, 5000):
        print(ms, useful_bounds(traces, ms * 1_000_000))
