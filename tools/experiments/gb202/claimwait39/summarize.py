"""Reproduce the medians and paired deltas in microseconds from relative times."""

import csv
import statistics as st
import sys
from pathlib import Path

SCOPES = {"continuous": 48, "hold": 48, "resume": 48, "slow": 12}
MODES = ("off", "on")


def read(path):
    data = {}
    with path.open(newline="") as stream:
        for row in csv.DictReader(stream):
            case, mode, first = (row.pop(k) for k in ("case", "mode", "first"))
            r = {k: int(v) for k, v in row.items()}
            i = r["pair"]
            key = case, i, mode
            if (
                key in data
                or min(r.values()) < 0
                or mode not in MODES
                or i >= 48
                or first != MODES[i % 2]
                or case not in SCOPES
                or (case == "slow" and i % 8 not in (0, 3))
                or r["full_ns"] != r["to_claim_ns"] + r["claim_ns"] + r["after_ns"]
                or r["outside_io_ns"] != r["full_ns"] - r["file_ns"] - r["directory_ns"]
                or r["permitted"] not in (0, 1)
                or r["forced_calls"] != 2 - r["permitted"]
                or (case != "resume" and r["permitted"] != int(case == "continuous"))
                or r["received_ns"] != r["delivery_ns"] + r["capture_ns"]
                or r["to_compute_ns"]
                != r["received_ns"] + r["wait_grant_ns"] + r["resume_ns"]
                or not 0
                <= r["received_before_file_return"]
                <= r["received_in_claim"]
                <= r["ack_in_claim"]
                <= int(case != "continuous" and mode == "on")
                or not 0 <= r["grant_in_claim"] <= r["received_in_claim"]
                or (case != "resume" and r["grant_in_claim"])
            ):
                raise ValueError(f"invalid row {key}")
            data[key] = r
    if len(data) != 2 * sum(SCOPES.values()):
        raise ValueError("incomplete pairs")
    return data


def summarize(data):
    out = csv.writer(sys.stdout, lineterminator="\n")
    out.writerow(
        [
            "case",
            "metric",
            "off_us",
            "on_us",
            "delta_us",
            "wins",
            "ab_delta",
            "ba_delta",
            "ab_wins",
            "ba_wins",
            "p90_off",
            "p90_on",
            "max_off",
            "max_on",
        ]
    )
    for case, n in SCOPES.items():
        pairs = sorted({i for c, i, _ in data if c == case})
        if len(pairs) != n or sum(i % 2 for i in pairs) != n // 2:
            raise ValueError("unbalanced order")
        for metric in data[case, pairs[0], "on"]:
            if not metric.endswith("_ns"):
                continue
            off, on = ([data[case, i, mode][metric] for i in pairs] for mode in MODES)
            if not any(off + on):
                continue
            delta = [b - a for a, b in zip(off, on, strict=True)]
            ab, ba = (
                [v for i, v in zip(pairs, delta, strict=True) if i % 2 == k]
                for k in range(2)
            )
            rank = (9 * n + 9) // 10 - 1
            out.writerow(
                [
                    case,
                    metric.removesuffix("_ns"),
                    *(f"{st.median(v) / 1000:.3f}" for v in (off, on, delta)),
                    sum(x < 0 for x in delta),
                    *(f"{st.median(v) / 1000:.3f}" for v in (ab, ba)),
                    *(sum(x < 0 for x in v) for v in (ab, ba)),
                    *(
                        f"{v / 1000:.3f}"
                        for v in (
                            sorted(off)[rank],
                            sorted(on)[rank],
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
