"""Reproduce the packet and clock estimates for the SPARK61 transport series.

Run python -m tools.clock_spark61_transport from the project root.
The observer used chronyd -x. These data cannot certify a system clock.
"""

import csv
import math
from pathlib import Path
from statistics import median, pstdev

from tools.clock_spark61 import FIELDS, diagnostic


def path_error_s(correction, adjusted, peer_delay, peer_disp, wire_delay, wire_disp):
    """Cover both centres and count the upstream uncertainty once."""
    fields = correction, adjusted, peer_delay, peer_disp, wire_delay, wire_disp
    if not all(math.isfinite(x) for x in fields):
        raise ValueError("nonfinite")
    if not 0 < peer_delay <= 0.46 or min(peer_disp, wire_delay, wire_disp) < 0:
        raise ValueError("distance")
    upstream = max(0.125, wire_delay / 2 + wire_disp)
    return (
        max(abs(correction), abs(correction - adjusted))
        + upstream
        + peer_delay / 2
        + peer_disp
    )


def observer_estimate(row):
    """Partial replay of the observer, with no live kernel or clock witness."""
    if row["clock"] != "Normal":
        return None
    corr, adj, delay, disp, latest, skew, residual = (
        float(row[k])
        for k in (
            "offset_s",
            "adjusted_s",
            "root_delay_s",
            "disp_s",
            "latest_err_s",
            "skew_ppm",
            "residual_ppm",
        )
    )
    if not all(math.isfinite(x) for x in (delay, disp, latest, skew, residual)):
        raise ValueError("nonfinite")
    if delay <= 0 or latest <= 0 or min(skew, disp) < 0:
        raise ValueError("tracking")
    path = path_error_s(
        corr,
        adj,
        float(row["peer_delay_s"]),
        float(row["peer_disp_s"]),
        float(row["wire_delay_s"]),
        float(row["wire_disp_s"]),
    )
    margin = 0.003 + 1.3 * (0.002101 + (skew + abs(residual) + 1) / 1e6)
    return max(abs(corr) + delay / 2 + disp, abs(corr - adj) + latest, path) + margin


def replay(rows):
    if not rows or rows[-1]["kind"] != "end" or len(rows) < 2:
        raise ValueError("missing terminal reading")
    intervals, rtt, settled = [], [], []
    for i, row in enumerate(rows, 1):
        if not int(row["tx"]) == int(row["good"]) == min(i, len(rows) - 1):
            raise ValueError("exchange count")
        if i < len(rows):
            if (
                row["kind"] != "sample"
                or int(row["sample"]) != i
                or row["profile"] != "True"
            ):
                raise ValueError("sample")
            fields = {k: int(row[k]) for k in FIELDS}
            if (
                fields["spark_pre_ns"] != 125_000_000
                or fields["spark_post_ns"] != 125_000_000
            ):
                raise ValueError("reserve")
            data = diagnostic(dict(fields, wire_ok=row["wire_ok"] == "True"))
            if row["failed"] or data["failed_checks"]:
                raise ValueError("exchange")
            for key, value in data.items():
                if key not in ("checks", "failed_checks") and int(row[key]) != value:
                    raise ValueError(key)
            intervals.append(data["hi_ns"])
            rtt.append(data["rtt_ns"] / 1e6)
        bound = observer_estimate(row)
        if bound is not None and 0 < float(row["skew_ppm"]) <= 100:
            settled.append((float(row["track_age_ms"]), bound))
    return {
        "samples": len(rtt),
        "median_ms": median(rtt),
        "sigma_ms": pstdev(rtt),
        "upper_ns": max(intervals),
        "first_fit_ms": settled[0][0] if settled else None,
        "max_estimate_s": max((entry[1] for entry in settled), default=None),
    }


def readings():
    path = (
        Path(__file__).resolve().parents[1]
        / "docs"
        / "gb202-spark61-transport-20261220.csv"
    )
    groups = {}
    with path.open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            groups.setdefault(row["series"], []).append(row)
    return groups


if __name__ == "__main__":
    for series, group in readings().items():
        print(series, replay(group))
