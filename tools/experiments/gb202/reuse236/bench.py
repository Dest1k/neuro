# SPDX-License-Identifier: MIT
"""Offline timing model for four independent progress histories."""
import argparse
import json
from pathlib import Path
import statistics
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.verify_fleet_window import _progress
from tools.experiments.gb202.reuse236.reuse import measure


def parse(snapshot):
    resumes = {}
    return _progress(snapshot, resumes), resumes


def snapshots(raw):
    """Stop at the final two complete progress rows, preserving other output."""
    ends = []
    offset = 0
    for line in raw.splitlines(keepends=True):
        offset += len(line)
        if line.startswith(b"NPROG1 ") and line.endswith(b"\n"):
            ends.append(offset)
    if len(ends) < 2:
        raise ValueError("two complete progress rows required")
    before, after = (raw[:i] for i in ends[-2:])
    return [before, bytes(bytearray(before)), after, bytes(bytearray(after))]


def bench(root, repeats):
    if type(repeats) is not int or repeats < 1:
        raise ValueError("positive repeat count required")
    histories = [snapshots((root / str(i) / "output").read_bytes()) for i in range(4)]
    counts = [len(parse(h[2])[0]) for h in histories]
    for h in histories:
        if h[0] is h[1] or h[2] is h[3] or len(parse(h[2])[0]) != len(parse(h[0])[0]) + 1:
            raise ValueError("invalid snapshot construction")
    spans = {}
    for trial in range(repeats + 1):
        results = [measure(parse, h, time.perf_counter_ns) for h in histories]
        if any(row["hits"] != 2 for row in results):
            raise ValueError("unexpected hit count")
        if not trial:
            continue
        for key in ("full_ns", "reuse_ns"):
            for name, indices in (("equal", (1, 3)), ("append", (2,)), ("all", range(4))):
                value = sum(row[key][i] for row in results for i in indices)
                # Equal includes two rounds. All is the entire four-round sequence.
                spans.setdefault(key[:-3] + "_" + name, []).append(value / (2 if name == "equal" else 1))
    return dict(repeats=repeats, rows=counts, ranks=len(histories),
                median_ms={k: round(statistics.median(v) / 1e6, 6) for k, v in spans.items()})


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path, help="directory with 0/output through 3/output")
    cli.add_argument("--repeats", type=int, default=31)
    args = cli.parse_args()
    print(json.dumps(bench(args.root, args.repeats), sort_keys=True))
