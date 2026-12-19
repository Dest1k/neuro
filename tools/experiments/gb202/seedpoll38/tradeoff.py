"""One injected HOLD compared with twelve independent uninterrupted transitions."""

import csv
import statistics as st
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from summarize import PAIRS, read


def report(data):
    out = csv.writer(sys.stdout, lineterminator="\n")
    out.writerow(
        [
            "hold",
            "cost",
            "gain_net_us",
            "positive",
            "off_first_us",
            "on_first_us",
            "positive_off_first",
            "positive_on_first",
        ]
    )
    for scenario, k in (("first", 1), ("repeat", 2)):
        for metric in ("fresh_ns", "after_poll_ns", "gap_ns"):
            net = []
            for pair in range(PAIRS):
                off = data[scenario, "off", pair, k]["hold_received_ns"]
                on = data[scenario, "on", pair, k]["hold_received_ns"]
                cost = sum(
                    data["continuous", "on", pair, j][metric]
                    - data["continuous", "off", pair, j][metric]
                    for j in range(1, 13)
                )
                net.append(off - on - cost)
            ab, ba = net[::2], net[1::2]
            out.writerow(
                [
                    scenario,
                    metric.removesuffix("_ns"),
                    f"{st.median(net) / 1000:.3f}",
                    sum(x > 0 for x in net),
                    *(f"{st.median(g) / 1000:.3f}" for g in (ab, ba)),
                    *(sum(x > 0 for x in g) for g in (ab, ba)),
                ]
            )


if __name__ == "__main__":
    report(
        read(
            Path(sys.argv[1])
            if len(sys.argv) > 1
            else Path(__file__).with_name("local.csv")
        )
    )
