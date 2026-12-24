# SPDX-License-Identifier: MIT
"""Offline B56 A/B comparison of four command maps inside a complete replay.

Requires the same B55 and KIT288 validator fixtures as test_delta291 and
the B56 archive. No device I/O. Time only the in-memory parser. Validate
both the complete returned phase state and the four captured prefixes.
"""
from copy import deepcopy
import gc
import json
from pathlib import Path
from statistics import median
import time

if __package__:
    from . import test_delta291 as base
    from .four_commands import four_commands
    from .test_commands293 import REPORT, B56
else:
    import test_delta291 as base
    from four_commands import four_commands
    from test_commands293 import REPORT, B56

REPLAY = "6f50fc9b8031e70de66c74c7fe3fe41d3f00ad76ed3f44eb7c562149db05df53"


def setup():
    root = Path(B56) / "worker-preserved"
    saved = json.loads(base.pinned(root / "result.json", REPORT))
    raw = {k: base.pinned(root / k / "output", saved["output_sha256"][k]) for k in base.RANKS}
    original = base.validators(lambda path: raw[path.parent.name])
    src = base.pinned(root / "worker25/bench_resident_loopback.py", REPLAY).decode()
    pos = src.index('    for i, device in enumerate(report["devices"]):', src.index("def _audit("))
    src = (src[:pos] + '    require(tuple(report["devices"]) == (0, 1, 2, 3), "order")\n'
           '    shared = four_commands(frames)\n' + src[pos:])
    src = src.replace("commands = _commands(frames, i, key)", "commands = shared[i]", 1)
    env = dict(vars(original), four_commands=four_commands)
    base.extract(env, src, "_audit")

    def sample(fn):
        report = deepcopy(saved)
        for stage in report["phases"]:
            stage["workers"] = {}
        captured = {}
        begin = time.process_time_ns()
        fn(root, report, capture=captured)
        return time.process_time_ns() - begin, report, captured

    def pair(reverse):
        a, b = original._audit, env["_audit"]
        if reverse:
            right, left = sample(b), sample(a)
        else:
            left, right = sample(a), sample(b)
        if left[1:] != right[1:] or set(left[2]) != set(base.RANKS):
            raise ValueError("replay mismatch")
        return left[0], right[0]

    return pair


def measure():
    pair = setup()
    enabled = gc.isenabled()
    try:
        gc.disable()
        for i in range(4):
            pair(i % 2)
        pairs = [pair(i % 2) for i in range(40)]
    finally:
        if enabled:
            gc.enable()
    for order, rows in (("all", pairs), ("AB", pairs[::2]), ("BA", pairs[1::2])):
        diff = [a-b for a, b in rows]
        print(order, dict(pairs=len(rows), faster=sum(t > 0 for t in diff),
                          original_ns=median(a for a, _ in rows), candidate_ns=median(b for _, b in rows),
                          paired_saving_ns=median(diff)))


if __name__ == "__main__":
    measure()
