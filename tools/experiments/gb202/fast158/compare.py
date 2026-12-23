# SPDX-License-Identifier: MIT
"""Compare bounded and fast in eight consecutive ABBA blocks, on a CPU only."""
import csv
from pathlib import Path
from statistics import mean, median
import subprocess
import sys

ORDER = ("bounded", "fast", "fast", "bounded")
BLOCKS = 8
FIELDS = "scenario rep calls issued cancelled setup_ns traffic_ns probe_ns series_ns".split()


def measure():
    rows = []
    for run, mode in enumerate(ORDER * BLOCKS):
        output = subprocess.check_output([f"./{mode}/bench"], text=True, timeout=10)
        data = csv.DictReader(output.splitlines(), delimiter=" ")
        if data.fieldnames != FIELDS:
            raise ValueError("unexpected PANEL155 columns")
        rows.extend(dict(run=str(run), mode=mode, **row) for row in data)
    return rows


def compare(rows):
    if len(rows) != BLOCKS * 4 * 16:
        raise ValueError("incomplete ABBA sequence")
    for i, row in enumerate(rows):
        run, series = divmod(i, 16)
        rep, index = divmod(series, 2)
        scenario = ("empty", "grant")[(rep + index) % 2]
        if (row["run"], row["mode"], row["scenario"], row["rep"]) != (
                str(run), ORDER[run % 4], scenario, str(rep)):
            raise ValueError(f"unexpected run order at row {i}")
        if (row["calls"], row["issued"], row["cancelled"]) != ("128", "128", "0"):
            raise ValueError(f"different work in row {i}")
        if not 0 < int(row["probe_ns"]) <= int(row["series_ns"]):
            raise ValueError(f"inconsistent clock readings at row {i}")
    for scenario in ("empty", "grant"):
        group = [r for r in rows if r["scenario"] == scenario]
        for field in ("probe_ns", "series_ns"):
            def cost(row):
                return int(row[field]) / 128_000  # microseconds per call

            first, second = [median(cost(r) for r in group if r["mode"] == mode)
                             for mode in ORDER[:2]]
            diffs = []
            for block in range(BLOCKS):
                a, b = [mean(cost(r) for r in group
                             if int(r["run"]) // 4 == block and r["mode"] == mode)
                        for mode in ORDER[:2]]
                diffs.append(a - b)
            print(f"{scenario} {field} medians={first:.4f}/{second:.4f} us "
                  f"change={100 * (second / first - 1):+.2f}% "
                  f"paired A-B={median(diffs):.4f} us "
                  f"[{min(diffs):.4f},{max(diffs):.4f}] "
                  f"faster={sum(d > 0 for d in diffs)}/{BLOCKS}")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--measure":
        target = Path(sys.argv[2])
        if not target.is_absolute() or target.exists():
            raise SystemExit("use a new absolute output path")
        measurements = measure()
        with target.open("x", newline="") as out:
            writer = csv.DictWriter(out, ["run", "mode", *FIELDS], lineterminator="\n")
            writer.writeheader()
            writer.writerows(measurements)
        compare(measurements)
    elif len(sys.argv) == 1:
        with Path(__file__).with_name("samples.csv").open(newline="") as source:
            compare(list(csv.DictReader(source)))
    else:
        raise SystemExit("usage: compare.py [--measure /new/output.csv]")
