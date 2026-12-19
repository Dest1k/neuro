"""Reproduce the paired table from relative intervals, without native binaries."""

import csv
import statistics as st
import sys
from pathlib import Path


def summarize(path):
    with path.open(newline="") as stream:
        raw = list(csv.DictReader(stream))
    data = {}
    counts = {"continuous": 12, "first": 1, "repeat": 2, "late": 12}
    for r in raw:
        scenario, mode, i, edge = (
            r["scenario"],
            r["mode"],
            int(r["pair"]),
            int(r["edge"]),
        )
        key = scenario, mode, i, edge
        if key in data or r["first"] != ("seed" if i % 2 else "stock"):
            raise ValueError("duplicate or misordered run")
        values = {
            k: int(v) for k, v in r.items() if k not in ("scenario", "mode", "first")
        }
        if (
            min(values.values()) < 0
            or mode not in ("stock", "seed")
            or not 1 <= edge <= counts[scenario]
            or not 0 <= i < 24
            or values["success"] != (min(2, edge) if mode == "seed" else 0)
            or values["hold"] != (scenario != "continuous" and edge == counts[scenario])
        ):
            raise ValueError("invalid row")
        data[key] = values
    if len(data) != 48 * sum(counts.values()):
        raise ValueError("incomplete results")
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(
        [
            "scope",
            "metric",
            "stock_us",
            "seed_us",
            "delta_us",
            "wins",
            "stock_first_wins",
            "seed_first_wins",
            "max_stock_us",
            "max_seed_us",
        ]
    )
    for scope, edges in [
        ("1", [1]),
        ("2", [2]),
        ("3-12", range(3, 13)),
        ("2-12", range(2, 13)),
        ("sum", range(1, 13)),
        ("first", [1]),
        ("repeat", [2]),
        ("late", [12]),
    ]:
        name = scope if scope in counts else "continuous"
        metrics = ["gap", "to_dir", "poll", "after_poll", "replay"]
        if scope == "sum":
            metrics.append("first_last")
        if name != "continuous":
            metrics += [
                "hold_wake",
                "hold_read",
                "hold_seen",
                "hold_ack",
                "hold_capture",
                "hold_received",
                "hold_denied",
                "cancel_sync",
                "retry_sync",
                "grant_next",
            ]
        for metric in metrics:

            def sample(mode, i, metric=metric, edges=edges, scope=scope, name=name):
                values = [data[name, mode, i, k][metric + "_ns"] for k in edges]
                return (sum(values) if scope == "sum" else st.fmean(values)) / 1000

            stock = [sample("stock", i) for i in range(24)]
            seed = [sample("seed", i) for i in range(24)]
            delta = [b - a for a, b in zip(stock, seed, strict=True)]
            wins = [x < 0 for x in delta]
            writer.writerow(
                [
                    scope,
                    metric,
                    *(f"{st.median(v):.3f}" for v in (stock, seed, delta)),
                    sum(wins),
                    sum(wins[::2]),
                    sum(wins[1::2]),
                    f"{max(stock):.3f}",
                    f"{max(seed):.3f}",
                ]
            )


if __name__ == "__main__":
    summarize(
        Path(sys.argv[1])
        if len(sys.argv) > 1
        else Path(__file__).with_name("local.csv")
    )
