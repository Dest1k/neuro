"""Fit scan_wall = A + B/width for equal 32-completion scanner workloads."""

import json
from pathlib import Path
import statistics
import sys


def fit(points):
    if len(points) < 2:
        raise ValueError("insufficient width observations")
    for width, scan_wall, _ in points:
        if type(width) is not int or width <= 0 or type(scan_wall) is not int:
            raise ValueError("invalid width observation")
    x = [1 / width for width, _, _ in points]
    y = [scan for _, scan, _ in points]
    mx, my = statistics.mean(x), statistics.mean(y)
    denominator = sum((value - mx) ** 2 for value in x)
    if denominator == 0:
        raise ValueError("widths do not identify call cost")
    b = sum((value - mx) * (scan - my) for value, scan in zip(x, y)) / denominator
    a = my - b * mx
    residuals = [scan - (a + b / width) for width, scan, _ in points]
    max_pct = max(abs(error) / scan * 100 for (_, scan, _), error in zip(points, residuals))
    outside4 = statistics.mean(outside for width, _, outside in points if width == 4)
    return dict(a_ns=a, b_ns=b, call_ns=b / 32,
                forecast8_scan_ns=a + b / 8,
                forecast8_timed_ns=a + b / 8 + outside4,
                outside4_ns=outside4,
                max_abs_residual_pct=max_pct)


def rows(documents):
    points = []
    fractions = []
    for document in documents:
        if document.get("completed_per_timed_arm") != 32:
            raise ValueError("workload is not 32 completions")
        for row in document["rows"]:
            saved = row["saved_ns"]
            fractions.append(saved["scan_wall_ns"] / saved["timed_ns"])
            for key in ("width1", "width2", "width4"):
                if key in row:
                    item = row[key]
                    points.append((item["width"], item["scan_wall_ns"],
                                   item["outside_scan_ns"]))
    return points, fractions


def main():
    if len(sys.argv) < 2:
        raise SystemExit("usage: cost134.py width129.json width132.json [...]")
    documents = [json.loads(Path(name).read_bytes()) for name in sys.argv[1:]]
    points, fractions = rows(documents)
    result = fit(points)
    result["scan_savings_fraction"] = statistics.mean(fractions)
    result["observations"] = len(points)
    print(json.dumps(result, sort_keys=True, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
