# SPDX-License-Identifier: MIT
"""Balanced local replay of two archived scans and synthetic final-line errors."""
from functools import partial
from itertools import permutations
import json
from pathlib import Path
from statistics import median
import sys
from time import perf_counter_ns

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools import verify_fleet_window as verify
from tools.experiments.gb202.window238 import prefixcost347, replay_select336 as archive
from tools.experiments.gb202.window238.test_progress344 import candidate, observe


def run(root):
    archive.read(Path(verify.__file__),
                 "dcfd63f01ca947186af40ceb895728f46a789f83ae6b1f9389b697ee327a3605")
    archive.read(Path(verify.__file__).with_name("test_miner_loopback.py"),
                 "09bbdcce66f45d3f6a73af15d6af1dce8638a9ebeae035422ecfe4aa53b10ed9")
    functions = (verify._progress, candidate, partial(prefixcost347.parse, verify._progress, verify.require))
    orders = list(permutations(range(3)))
    for epoch, cases in enumerate(archive.prepare(root), 1):
        for suffix in (b"", b"NPROG1 -1 0 0\n"):
            inputs = [case[0] + suffix for case in cases]
            expected = [observe(functions[0], raw) for raw in inputs]
            for result, _ in expected:
                archive.verify(result == (ValueError, ("invalid progress",)) if suffix else bool(result) and isinstance(result, list))
            samples = []
            for trial, order in enumerate(orders * 5):
                timings = [None] * 3
                for index in order:
                    start = perf_counter_ns()
                    outcomes = [observe(functions[index], raw) for raw in inputs]
                    timings[index] = perf_counter_ns() - start
                    archive.verify(outcomes == expected)
                    del outcomes
                if trial >= len(orders):
                    samples.append(timings)
            yield dict(epoch=epoch, synthetic_error=bool(suffix), bytes=sum(map(len, inputs)),
                       columns=["reference", "progress344", "prefixcost347"],
                       medians_ns=list(map(median, zip(*samples))),
                       faster_than_344=sum(new < old for _, old, new in samples), samples_ns=samples)


if __name__ == "__main__":
    print(json.dumps(list(run(Path(sys.argv[1]))), indent=2))
