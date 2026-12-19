"""Reproduce the CPU comparison from the published relative timings."""

import csv
import statistics as st
import sys
from pathlib import Path

PAIRS = 48
COUNTS = {"continuous": 12, "first": 1, "repeat": 2}
MODES = ("off", "on")


def read(path):
    data = {}
    with path.open(newline="") as stream:
        for row in csv.DictReader(stream):
            scenario, mode, first = (row.pop(k) for k in ("scenario", "mode", "first"))
            r = {k: int(v) for k, v in row.items()}
            edge, i = r["edge"], r["pair"]
            key = scenario, mode, i, edge
            hold = int(scenario != "continuous" and edge == COUNTS[scenario])
            if (
                key in data
                or min(r.values()) < 0
                or mode not in MODES
                or i >= PAIRS
                or not 1 <= edge <= COUNTS[scenario]
                or first != MODES[i % 2]
                or r["success"] != min(2, edge)
                or r["hold"] != hold
                or r["fresh_data"] != int(mode == "on" and hold)
                or r["fresh_empty"] != int(mode == "on" and not hold)
                or r["final_data"] > int(mode == "off" and hold)
                or (mode == "off" and r["fresh_ns"])
                or (mode == "on" and hold and not r["ack_before_ready"])
            ):
                raise ValueError(f"invalid edge {key}")
            data[key] = r
    if len(data) != PAIRS * len(MODES) * sum(COUNTS.values()):
        raise ValueError("incomplete results")
    return data


def summarize(data):
    out = csv.writer(sys.stdout, lineterminator="\n")
    out.writerow(
        [
            "scope",
            "metric",
            "off_us",
            "on_us",
            "delta_us",
            "wins",
            "off_first_wins",
            "on_first_wins",
            "off_first_delta",
            "on_first_delta",
            "delta17",
            "delta32",
            "max_off",
            "max_on",
        ]
    )
    for scope, count in COUNTS.items():
        metrics = ["to_dir", "poll", "fresh", "replay", "after_poll", "gap"]
        if scope == "continuous":
            metrics.append("first_last")
        else:
            metrics.extend(
                [
                    "hold_wake",
                    "hold_read",
                    "hold_ack",
                    "hold_capture",
                    "hold_received",
                    "hold_denied",
                    "cancel_sync",
                    "retry_sync",
                    "grant_next",
                    "hold_next",
                ]
            )
        edges = range(1, count + 1) if scope == "continuous" else [count]
        for metric in metrics:
            off, on = (
                [
                    sum(data[scope, mode, i, k][metric + "_ns"] for k in edges)
                    for i in range(PAIRS)
                ]
                for mode in MODES
            )
            delta = [b - a for a, b in zip(off, on, strict=True)]
            groups = (delta, delta[::2], delta[1::2])
            ranks = sorted(delta)
            out.writerow(
                [
                    scope,
                    metric,
                    *(f"{st.median(v) / 1000:.3f}" for v in (off, on, delta)),
                    *(sum(x < 0 for x in v) for v in groups),
                    *(
                        f"{v / 1000:.3f}"
                        for v in (
                            st.median(groups[1]),
                            st.median(groups[2]),
                            ranks[16],
                            ranks[31],
                            max(off),
                            max(on),
                        )
                    ),
                ]
            )


if __name__ == "__main__":
    summarize(
        read(
            Path(sys.argv[1])
            if len(sys.argv) > 1
            else Path(__file__).with_name("local.csv")
        )
    )
