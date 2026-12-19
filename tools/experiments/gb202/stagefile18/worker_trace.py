# SPDX-License-Identifier: MIT
"""Check phase and publication in three Linux miner_ledger_test strace logs."""
import re
import sys
from pathlib import Path


def calls(path):
    # A worker's fsync can complete long after the parent has marked another
    # attempt. Join split strace records and preserve the original entry index.
    pending = {}
    with path.open() as trace:
        for index, line in enumerate(trace):
            tid, call = line.rstrip().split(None, 1)
            if call.endswith("<unfinished ...>"):
                if tid in pending:
                    raise ValueError(f"{path}: overlapping calls for {tid}")
                pending[tid] = index, call.split("<unfinished")[0]
                continue
            if call.startswith("<... "):
                index, start = pending.pop(tid)
                call = start + call.split(" resumed>", 1)[1]
            yield index, tid, call
    if pending:
        raise ValueError(f"{path}: incomplete trace")


def check(path, mode):
    records = sorted(calls(path))
    ok = [row for row in records if row[2].endswith("= 0")]
    writes = [(n, tid, s) for n, tid, s in ok if s.startswith("fsync(") and ".stage18>" in s]

    def writers(name):
        return [(n, tid) for n, tid, s in writes if f"/{name}.ledger.stage18>" in s]

    for end in ("clean", "crash"):
        if len(writers("before-" + end)) != int(mode == "B"):
            raise ValueError(f"{path}: wrong forecast count before any computation")
        if len(writers("combined-" + end)) != int(mode != "A"):
            raise ValueError(f"{path}: wrong forecast count after seven misses")

    # grouped_writes marks the ledger timestamp before reserve and before finish.
    marks = [(n, tid) for n, tid, s in ok
             if s.startswith("utimensat(") and '/combined-writes.ledger"' in s]
    if len(marks) != 128 or len({tid for _, tid in marks}) != 1:
        raise ValueError(f"{path}: missing or ambiguous attempt markers")
    threads = writers("combined-writes")
    if len(threads) != int(mode != "A"):
        raise ValueError(f"{path}: unexpected number of writers")
    phase = None
    for sync, child in threads:
        start, = [n for n, tid, s in records
                  if tid == marks[0][1] and re.match(r"clone3?\(", s)
                  and s.endswith("= " + child) and n < sync]
        phase = sum(n < start for n, _ in marks)
        if phase != {"B": 0, "C": 2}[mode]:
            raise ValueError(f"{path}: writer started after {phase} markers")

    renames = [s for _, _, s in ok if s.startswith("rename(") and '/window.ledger.reference")' in s]
    expected = ["next"] + ["next" if mode == "A" else "stage18"] * 16
    if len(renames) != len(expected) or any(
        f'/window.ledger.reference.{suffix}",' not in s for s, suffix in zip(renames, expected)
    ):
        raise ValueError(f"{path}: unexpected publication sequence")
    print(mode, "markers before writer", phase, "staged rollovers", expected.count("stage18"))


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("usage: worker_trace.py A.trace B.trace C.trace")
    for mode, name in zip("ABC", sys.argv[1:]):
        check(Path(name), mode)
