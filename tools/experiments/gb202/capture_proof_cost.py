"""Fresh Linux CPU measurements of the two compact fixture targets.

The archived comparison is reproducible with proof_cost.py alone.
This reduced capture omits /proc sampling and keeps only relative timings.
"""

import argparse
import json
import os
import select
import signal
import time
from contextlib import ExitStack
from hashlib import sha256
from pathlib import Path

if __package__:
    from .proof_cost import CELLS, require, schedule, summary, validate
else:
    from proof_cost import CELLS, require, schedule, summary, validate


STREAM = "b6d5a9f9c46a897fe2dfcd2986ef45cc8b99fe62ff56be6ce29a748fdd0c7a7a"
HEADER_LINE = "92bcbbddf638067908928a0f7c7a6282d3261362680670aaff372fcfc803356e"


def parse(stderr, variant, release):
    header, labels, *lines = stderr.splitlines(keepends=True)
    require(sha256(header).hexdigest() == HEADER_LINE)
    require(labels == b"index attempt build_ns verify_ns\n")
    require(len(lines) == (80 if variant == "bounds" else 40))
    calls = []
    for k, line in enumerate(lines[:40]):
        index, attempt, build, verify = map(int, line.split())
        require((index, attempt) == (k, 17 * k % 64))
        call = [build, verify]
        if variant == "bounds":
            tag, *fields = lines[40 + k].split()
            start, built, end = map(int, fields)
            require(
                tag == b"bounds" and (built - start, end - built) == (build, verify)
            )
            call.append(start - release)
        calls.append(call)
    return calls


def group(executable, variant, cell, block):
    count, rayon = CELLS[cell]
    mask = os.sched_getaffinity(0)
    env = {"RAYON_NUM_THREADS": str(rayon), "LC_ALL": "C", "CUDA_VISIBLE_DEVICES": ""}
    with ExitStack() as stack:

        def opened(fd):
            return stack.enter_context(os.fdopen(fd, "rb", buffering=0))

        outs = [
            (opened(os.memfd_create("proof")), opened(os.memfd_create("time")))
            for _ in range(count)
        ]
        start, release = os.pipe()
        ready, signal_ready = os.pipe()
        for fd in (start, ready, signal_ready):
            stack.callback(os.close, fd)
        children = {}
        pending = {}
        workers = [None] * count
        try:
            for slot, (out, err) in enumerate(outs):
                pid = os.fork()
                if pid == 0:
                    try:
                        os.close(release)
                        signal.alarm(40)
                        os.dup2(out.fileno(), 1)
                        os.dup2(err.fileno(), 2)
                        require(os.sched_getaffinity(0) == mask)
                        require(os.write(signal_ready, b"1") == 1)
                        require(os.read(start, 1) == b"")
                        os.execve(executable, [str(executable)], env)
                    finally:
                        os._exit(120)
                children[pid] = slot
                fd = os.pidfd_open(pid)
                stack.callback(os.close, fd)
                pending[fd] = pid
            for _ in range(count):
                require(
                    select.select([ready], [], [], 5)[0] and os.read(ready, 1) == b"1"
                )
            begin = time.monotonic_ns()
            os.close(release)
            release = None
            while pending:
                exited, _, _ = select.select(list(pending), [], [], 40)
                require(exited)
                for fd in exited:
                    elapsed = time.monotonic_ns() - begin
                    pid = pending.pop(fd)
                    _, status, usage = os.wait4(pid, 0)
                    slot = children.pop(pid)
                    require(os.waitstatus_to_exitcode(status) == 0)
                    workers[slot] = {
                        "elapsed_ns": elapsed,
                        "cpu_us": round((usage.ru_utime + usage.ru_stime) * 1e6),
                    }
        finally:
            for pid in children:
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                os.waitpid(pid, 0)
            if release is not None:
                os.close(release)
        for worker, (out, err) in zip(workers, outs):
            require(os.fstat(out.fileno()).st_size == 5372368)
            require(sha256(os.pread(out.fileno(), 5372368, 0)).hexdigest() == STREAM)
            worker["calls"] = parse(os.pread(err.fileno(), 16384, 0), variant, begin)
        return {"block": block, "variant": variant, "cell": cell, "workers": workers}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    cache = (args.build / "CMakeCache.txt").read_text().splitlines()
    for flag in (
        "NEURO_COMPACT_WITNESS:BOOL=OFF",
        "NEURO_ENABLE_CUDA:BOOL=OFF",
        "NEURO_ENABLE_PROOF:BOOL=ON",
        "CMAKE_BUILD_TYPE:STRING=Release",
    ):
        require(flag in cache)
    binaries = {
        "stock": args.build / "neuro_compact_proof_series",
        "bounds": args.build / "neuro_compact_proof_times",
    }
    require(all(p.is_file() for p in binaries.values()))
    with args.out.open("x") as out:
        rows = [group(binaries[v], v, cell, block) for v, block, cell in schedule()]
        report = summary(validate(rows))
        for row in rows:
            print(json.dumps(row, separators=(",", ":")), file=out)
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
