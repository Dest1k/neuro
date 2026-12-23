"""Offline test of the actual bundle and the generated native time limits."""

from pathlib import Path
import re
import runpy
import sys

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here), str(here.parent / "steady192")]
from check_stack import check_stack
from check192 import exercise
from compose193 import compose, digest, read_kit


def number(data, pattern):
    value, = re.findall(pattern, data)
    return int(value)


def verify(base, out, build):
    if not __debug__:
        raise ValueError("assertions required")
    files = read_kit(out, digest((out / "SHA256SUMS").read_bytes()))
    assert files == compose(base, out, build / "bounded193_miner")
    source = runpy.run_path(str(base / "test_bundle.py"))["build"]
    target = runpy.run_path(str(out / "test_bundle.py"))["build"]
    assert source("A") == target("A")
    before, after = source("B"), target("B")
    assert before.keys() == after.keys()
    assert {k for k in after if after[k] != before[k]} == {"release/worker25.py"}
    worker = after["release/worker25.py"]
    assert worker == files["./worker25.py"]
    parent = files["./package/parent25.py"]
    peer = files["./package/bench_pearl_peer.py"]
    unit = (build / "fleet146_miner.cpp").read_bytes()
    alarm = (build / "bounded193_lifetime.hpp").read_bytes()
    assert b'#include "bounded193_lifetime.hpp"' in unit
    original = (here.parent / "live19/lifetime.hpp").read_bytes()
    assert alarm == original.replace(b"{45, 0}", b"{99, 0}")
    exact = number(unit, rb'max_seconds != (\d+)')
    args = [
        number(worker, rb'self\._live\((70_\d+) \* MS\)'),
        number(worker, rb'self\.until = clock\(\) \+ (\d+) \* NS'),
        number(parent, rb"NEURO_MAX_SECONDS='(\d+)'"), exact, exact,
        number(alarm, rb'budget\{\{0, 0\}, \{(\d+), 0\}\}'),
        number(parent, rb'end = time\.monotonic\(\) \+ (\d+)'),
        number(peer, rb'\nTIMEOUT = (\d+)'),
    ]
    assert check_stack(*args) == (19550, 4000, 5000, 1000, 20000)
    for changed in ({3: 1, 4: 40, 5: 45}, {3: 1, 4: 40}, {5: 45},
                    {0: 90000}, {1: 94}, {6: 99}, {7: 100}, {3: True}):
        try:
            check_stack(*(changed.get(i, n) for i, n in enumerate(args)))
        except ValueError:
            continue
        raise AssertionError(changed)
    print("unchanged workload and recovery, profile", args)
    exercise(worker)


if __name__ == "__main__":
    verify(*(Path(s).resolve() for s in sys.argv[1:]))
