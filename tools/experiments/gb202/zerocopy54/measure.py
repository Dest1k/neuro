"""Measure whole host calls on the same logical CPU, with alternating order."""

import os
import statistics
import subprocess
import sys
from pathlib import Path


def run(build, variant, mode):
    raw = subprocess.check_output(
        [build / variant, mode], text=True, timeout=30
    ).strip()
    fields = raw.split(",")
    counts = tuple(map(int, fields[4:6]))
    expected = (6, 7) if mode == "check" else (1, 128)
    if counts != (expected if variant == "copy" else (0, 0)):
        raise ValueError(f"{variant} {mode} build/import count {counts}")
    return raw, fields[6], tuple(map(int, fields[:4]))


def main(build, path):
    cpu = min(os.sched_getaffinity(0) - {0} or os.sched_getaffinity(0))
    os.sched_setaffinity(0, {cpu})
    print(f"CPU {cpu}", flush=True)
    if run(build, "stock", "check")[1] != run(build, "copy", "check")[1]:
        raise ValueError("A/B/A or fallback mismatch")
    results = []
    ref = None
    with path.open("x", encoding="ascii") as out:
        print(
            "pair,position,variant,cold_ns,first_ns,reuse_sum_ns,steady_sum_ns,"
            "builds,imports,output",
            file=out,
        )
        for pair in range(12):
            order = ("stock", "copy") if pair % 2 == 0 else ("copy", "stock")
            row = {}
            for pos, variant in enumerate(order):
                raw, digest, row[variant] = run(build, variant, "time")
                if ref is None:
                    ref = digest
                if digest != ref:
                    raise ValueError("series mismatch")
                print(pair + 1, pos + 1, variant, raw, sep=",", file=out, flush=True)
            results.append(row)
    for label, fn in [
        ("cold", lambda x: x[0]),
        ("first", lambda x: x[1]),
        ("reuse", lambda x: x[2] / 127),
        ("steady", lambda x: x[3] / (129 * 63)),
        ("all", lambda x: sum(x)),
    ]:
        a = [fn(r["stock"]) / 1000 for r in results]
        b = [fn(r["copy"]) / 1000 for r in results]
        diff = [u - v for u, v in zip(a, b, strict=True)]
        print(
            label,
            "median us",
            statistics.median(a),
            statistics.median(b),
            "paired",
            statistics.median(diff),
            "positive",
            sum(x > 0 for x in diff),
        )


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
