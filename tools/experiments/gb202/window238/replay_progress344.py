# SPDX-License-Identifier: MIT
"""Paired CPU times for four archived prefixes. Outputs no log content."""
from functools import partial
from pathlib import Path
import json
from statistics import median
import sys
from time import perf_counter_ns

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools import verify_fleet_window as verify
from tools.experiments.gb202.window238 import progress344, replay_select336 as archive


def measure(fn, data):
    before = perf_counter_ns()
    result = []
    for raw in data:
        resumes = {}
        result.append((fn(raw, resumes), list(resumes.items())))
    return perf_counter_ns()-before, result


def run(root):
    archive.read(Path(verify.__file__),
                 "dcfd63f01ca947186af40ceb895728f46a789f83ae6b1f9389b697ee327a3605")
    archive.read(Path(verify.__file__).with_name("test_miner_loopback.py"),
                 "09bbdcce66f45d3f6a73af15d6af1dce8638a9ebeae035422ecfe4aa53b10ed9")
    functions = [verify._progress, partial(progress344.parse, verify._progress)]
    for epoch, cases in enumerate(archive.prepare(root), 1):
        inputs = [case[0] for case in cases]
        expected = measure(functions[0], inputs)[1]
        pairs = []
        for i in range(24):
            times = [None, None]
            for j in (i % 2, 1 - i % 2):
                times[j], output = measure(functions[j], inputs)
                archive.verify(output == expected)
            if i >= 4:
                pairs.append(times)
        yield dict(epoch=epoch, rows=sum(len(rows) for rows, _ in expected),
                   bytes=sum(map(len, inputs)), faster=sum(b < a for a, b in pairs),
                   medians_ns=[[median(col) for col in zip(*pairs[start::2])] for start in range(2)],
                   pairs_ns=pairs)


if __name__ == "__main__":
    print(json.dumps(list(run(Path(sys.argv[1]))), indent=2))
