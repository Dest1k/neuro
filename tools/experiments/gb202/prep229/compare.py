# SPDX-License-Identifier: MIT
"""Compare host timings on full ABBA / BAAB blocks. Report ns per call."""
import argparse
import json
from pathlib import Path
import re
import statistics
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from paired_phase import paired_phase

COUNTS = dict(empty=4096, cold=1, transition=8, resume=279, jump_start=1, jump4=15,
              second_wall=288, second_cpu=288)


def parse(text):
    values = {}
    digest = None
    for line in text.splitlines():
        fields = line.split()
        if len(fields) == 2 and fields[0] == "digest" and digest is None:
            digest = fields[1]
        elif len(fields) == 3 and fields[0] in COUNTS and fields[0] not in values:
            key, n, ns = fields
            if int(n) != COUNTS[key] or int(ns) <= 0:
                raise ValueError("unexpected count or duration")
            values[key] = int(ns)
        else:
            raise ValueError("unknown or duplicate row")
    if values.keys() != COUNTS.keys() or not re.fullmatch("[0-9a-f]{64}", digest or ""):
        raise ValueError("incomplete trial")
    return dict(ns=values, digest=digest)


def run(a, b, blocks):
    rows = []
    for i in range(blocks):
        for label in ("ABBA" if i % 2 == 0 else "BAAB"):
            exe = a if label == "A" else b
            out = subprocess.run([str(exe.resolve())], text=True, stdout=subprocess.PIPE,
                                 check=True, timeout=60)
            rows.append(dict(variant=label, **parse(out.stdout)))
    return rows


def summary(rows):
    if not rows or len({r["digest"] for r in rows}) != 1:
        raise ValueError("mismatched outputs")
    if not re.fullmatch("[0-9a-f]{64}", rows[0]["digest"]):
        raise ValueError("missing digest")
    result = {}
    for key, n in COUNTS.items():
        data = [(r["variant"], r["ns"][key], n) for r in rows]
        metrics = paired_phase(data)
        for label in ("A", "B"):
            metrics[label] = statistics.median(v for k, v, _ in data if k == label) / n
        result[key] = {k: round(float(v), 3) for k, v in metrics.items()}
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--build", type=Path)
    parser.add_argument("--blocks", type=int, default=8)
    parser.add_argument("--save", type=Path)
    args = parser.parse_args()
    if args.blocks < 1:
        parser.error("positive block count required")
    if args.build:
        rows = run(args.build / "prep229_original_bench",
                   args.build / "prep229_candidate_bench", args.blocks)
    else:
        rows = json.loads((HERE / "samples.json").read_bytes())
    report = summary(rows)
    if args.save:
        with args.save.open("x") as f:
            json.dump(rows, f, indent=2)
            f.write("\n")
    for name in report:
        print(name, report[name])
