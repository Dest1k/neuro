# SPDX-License-Identifier: MIT
"""Time the last callback separately from earlier work. Synthetic CPU only."""
from dataclasses import asdict
import gc
import hashlib
from pathlib import Path
from statistics import median
import sys
from time import perf_counter_ns

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_shadow382 import DATA, PLAN, feed, pair
from tools.experiments.gb202.decode359.probe359 import Probe, Snapshot, Stream
from tools.experiments.gb202.decode359.tap359 import Capture


def original(path):
    source = Path(path).read_bytes()
    if hashlib.sha256(source).hexdigest() != "5e50fe6da5fa19a6a3d3167b5366283ed0887dacf34019dcf42c3d1f2966ac1f":
        raise ValueError("unexpected JOIN382 revision")
    scope = {}
    exec(compile(source, "<JOIN382>", "exec"), scope)
    return scope["JoinCoordinator"]


def prepare(coordinator, groups):
    if coordinator:
        a, b = [Capture(lambda *_: None, lambda: None) for _ in range(2)]
        old = coordinator(probe=Probe(PLAN), captures=(a, b), gateway=DATA.gateway,
                          engine=DATA.engine, safety=DATA.safety,
                          specs=tuple(map(asdict, DATA.slots)), snapshot_type=Snapshot,
                          stream_type=Stream)
        feed(a, b"S", 10)
        feed(b, b"S", 11)

        def finish():
            feed(b, b"T", 21, 1)
            return old.assess_once(30).reason
    else:
        shadow = pair()
        a, b = shadow.channels

        def finish():
            feed(b, b"T", 21, 1)
            return shadow.outcome

    def prefix():
        for i in range(groups):
            feed(a, b"T", 12 + (8*i)//groups, i+1)

    return prefix, finish


def sample(coordinator, groups, batch=8):
    items = [prepare(coordinator, groups) for _ in range(batch)]
    start = perf_counter_ns()
    for prefix, _ in items:
        prefix()
    split = perf_counter_ns()
    results = [finish() for _, finish in items]
    stop = perf_counter_ns()
    if results != ["decode"] * batch:
        raise RuntimeError("unexpected shadow classification")
    return (stop-split)/batch/1000, (stop-start)/batch/1000


def main(path):
    old = original(path)
    print("groups,scan_last_us,rolling_last_us,scan_total_us,rolling_total_us")
    for n in (1, 32, 200, 4096):
        samples = []
        for i in range(32):
            gc.collect()
            gc.disable()
            try:
                order = (old, None) if i % 2 == 0 else (None, old)
                run = {impl: sample(impl, n) for impl in order}
            finally:
                gc.enable()
            if i:
                samples.append([run[impl][j] for j in (0, 1) for impl in (old, None)])
        print(n, *(round(median(c), 3) for c in zip(*samples)), sep=",")


if __name__ == "__main__":
    main(sys.argv[1])
