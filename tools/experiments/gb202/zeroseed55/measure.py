"""One fixed logical CPU, complete permutations per path and separate processes."""

import csv
import itertools
import os
import statistics
import subprocess
import sys
from pathlib import Path

variants = {"replay": ("stock", "copy", "seed"), "reset": ("stock", "seed")}


def run(build, case, variant, path):
    raw = (
        subprocess.check_output([build / variant, case, path], text=True, timeout=30)
        .strip()
        .split(",")
    )
    counts = tuple(map(int, raw[4:6]))
    expected = (0, 0)
    if variant == "seed":
        expected = (7, 6 if path == "replay" else 8) if case == "check" else (1, 127)
    if variant == "copy":
        expected = (1, 128)
    if len(raw) != 7 or counts != expected:
        raise ValueError((variant, case, path, raw))
    return raw


def report(rows):
    for path, binaries in variants.items():
        by_variant = {
            v: [
                tuple(
                    int(r[k]) / 1000
                    for k in ("cold_ns", "first_ns", "reuse_sum_ns", "steady_sum_ns")
                )
                for r in rows
                if r["path"] == path and r["variant"] == v
            ]
            for v in binaries
        }
        for v, entries in by_variant.items():
            first = [x[1] for x in entries]
            print(path, v, "first min/max us", min(first), max(first))
        for name, metric in [
            ("first", lambda r: r[1]),
            ("reuse", lambda r: r[2] / 127),
            ("steady", lambda r: r[3] / 8127),
            ("total", sum),
        ]:
            values = {v: [metric(x) for x in by_variant[v]] for v in binaries}
            print(
                path,
                name,
                "medians us",
                *(round(statistics.median(t), 3) for t in values.values()),
            )
            for ref in binaries[:-1]:
                pairs = list(zip(values[ref], values["seed"], strict=True))
                print(
                    "relative to",
                    ref,
                    round(statistics.median(100 * (a - b) / a for a, b in pairs), 3),
                    "% faster",
                    sum(a > b for a, b in pairs),
                    "of",
                    len(pairs),
                )


def main(build, output):
    cpu = min(os.sched_getaffinity(0) - {0} or os.sched_getaffinity(0))
    os.sched_setaffinity(0, {cpu})
    print("CPU", cpu)
    checks = {
        run(build, "check", v, path)[6] for path in variants for v in ("stock", "seed")
    }
    if len(checks) != 1:
        raise ValueError("A/B/A mismatch")
    with (
        Path(__file__).resolve().parents[1] / "zerocopy54" / "local.csv"
    ).open() as reference:
        previous = {r["output"] for r in csv.DictReader(reference)}
    if len(previous) != 1:
        raise ValueError("reference mismatch")
    orders = {k: list(itertools.permutations(v)) for k, v in variants.items()}
    with output.open("x", encoding="ascii", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(
            [
                "round",
                "path",
                "position",
                "variant",
                "cold_ns",
                "first_ns",
                "reuse_sum_ns",
                "steady_sum_ns",
                "builds",
                "imports",
                "output",
            ]
        )
        for i in range(12):
            for path in (
                ("replay", "reset") if (i // 2) % 2 == 0 else ("reset", "replay")
            ):
                options = orders[path]
                for pos, v in enumerate(options[i % len(options)]):
                    raw = run(build, "time", v, path)
                    if raw[6] not in previous:
                        raise ValueError("comparison mismatch")
                    writer.writerow([i + 1, path, pos + 1, v, *raw])
                    stream.flush()
    with output.open() as stream:
        report(list(csv.DictReader(stream)))


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
