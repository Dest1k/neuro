"""Reproduce the two offline error budgets of SPARK63. Never grants admission."""

import csv
import math
from pathlib import Path
from statistics import median, pstdev

from tools.clock_spark61 import FIELDS, diagnostic
from tools.clock_spark61_transport import observer_estimate

CAP = 125_000_000
MEASURES = (
    "lo_ns",
    "hi_ns",
    "reserve_ns",
    "bound_ns",
    "center_low_ns",
    "center_high_ns",
)


# The final reading carries observer state only, without an extra exchange.
PACKET_FIELDS = (
    *FIELDS, "wire_ok", "span_ns", "independent",
    *(f"{mode}_{field}" for mode in ("actual", "cap") for field in (*MEASURES, "failure")),
)


def records():
    path = Path(__file__).resolve().parents[1] / "docs" / "gb202-spark63-20261220.csv"
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def compare(row):
    """Use matched before/after evidence and separately the unchanged live ceiling."""
    sample = {name: int(row[name]) for name in FIELDS}
    if row["wire_ok"] != "True" or not 2 <= int(row["independent"]) <= 3:
        raise ValueError("unverified")
    if not 0 < int(row["span_ns"]) < 600_000_000:
        raise ValueError("span")
    if not all(0 < sample[k] <= CAP for k in ("spark_pre_ns", "spark_post_ns")):
        raise ValueError("coverage")
    results = {}
    for mode in ("actual", "cap"):
        if mode == "cap":
            sample.update(spark_pre_ns=CAP, spark_post_ns=CAP)
        out = diagnostic(dict(sample, wire_ok=True))
        if any(out[k] is None or out[k] != int(row[f"{mode}_{k}"]) for k in MEASURES):
            raise ValueError("interval")
        if ",".join(out["failed_checks"]) != row[f"{mode}_failure"]:
            raise ValueError("verdict")
        results[mode] = out
    return results


def replay(rows):
    if len(rows) < 2 or rows[-1]["kind"] != "end":
        raise ValueError("terminal")
    estimates, packets, rtts = [], [], []
    previous = 0.0
    rejected = []
    over_limit = []
    spans = []
    fractions = []
    remainder = []
    for i, row in enumerate(rows, 1):
        age = float(row["track_age_ms"])
        if not math.isfinite(age) or age <= previous or int(row["sample"]) != i:
            raise ValueError("chronology")
        previous = age
        count = min(i, len(rows) - 1)
        if any(int(row[k]) != count for k in ("tx", "rx", "valid")):
            raise ValueError("count")
        if i < len(rows):
            if row["kind"] != "sample":
                raise ValueError("row")
            if row["tests"] == "111-111-1101":
                rejected.append(i)
            elif row["tests"] != "111-111-1111":
                raise ValueError("unrecognised flags")
            packets.append(compare(row))
            span = int(row["span_ns"])
            elapsed = int(row["rtt_ns"])
            if span > elapsed:
                raise ValueError("inconsistent time spans")
            spans.append(span / 1e6)
            fractions.append(span / elapsed)
            remainder.append((elapsed - span) / 1e6)
            rtts.append(elapsed / 1e6)
        elif any(row[k] for k in PACKET_FIELDS):
            raise ValueError("extra packet")
        elif row["tests"] != rows[-2]["tests"]:
            raise ValueError("terminal flags")
        if int(row["good"]) != count - len(rejected):
            raise ValueError("good count")
        if not math.isfinite(float(row["skew_ppm"])) or float(row["skew_ppm"]) < 0:
            raise ValueError("skew")
        if row["clock"] not in ("Normal", "Not synchronised"):
            raise ValueError("clock")
        estimate = observer_estimate(row)
        if estimate is None:
            if row["estimate_ns"]:
                raise ValueError("premature")
        else:
            bound = math.ceil(estimate * 1e9)
            if bound != int(row["estimate_ns"]):
                raise ValueError("estimate")
            if 0 < float(row["skew_ppm"]) <= 100:
                estimates.append((age, bound))
                if bound >= 1_000_000_000:
                    over_limit.append(i)
    summary = {
        "count": len(packets),
        "rejected_by_guest": rejected,
        "observer_over_limit": over_limit,
        "median_inside_ms": median(spans),
        "median_fraction": median(fractions),
        "median_remainder_ms": median(remainder),
        "median_ms": median(rtts),
        "sigma_ms": pstdev(rtts),
        "first_fit_ms": estimates[0][0] if estimates else None,
        "max_estimate_ns": max((v for _, v in estimates), default=None),
    }
    for mode in ("actual", "cap"):
        summary[mode] = {
            "lower_ns": min(v[mode]["lo_ns"] for v in packets),
            "upper_ns": max(v[mode]["hi_ns"] for v in packets),
            "rejected": [
                i for i, v in enumerate(packets, 1) if v[mode]["failed_checks"]
            ],
        }
    return summary


if __name__ == "__main__":
    print(replay(records()))
