"""Synthetic compact counter, one worker. stdin NIF1 and files only."""

import json
import os
import select
import signal
import sys
from pathlib import Path
from time import perf_counter_ns as now
from time import time_ns

signal.alarm(7)
assert __debug__ and "Seccomp:\t2" in Path("/proc/self/status").read_text().splitlines()
slot, generation = int(sys.argv[1]), sys.argv[2]
assert slot in range(4) and len(generation) == 32
record = {
    "identity": [slot, os.getpid(), generation],
    "inputs": [],
    "completions": [],
    "cancelled": [],
}
admit = submit = done = tiles = seq = grants = 0
pending = None
active = False


def progress(duty):
    print("NPROG1", now(), tiles, duty, flush=True)


def finish(s):
    global admit, submit, done, tiles
    previous = done
    admit = now()
    submit = now()
    visited = sum(1 for i in range(0, 1536, 8) for j in range(0, 5120, 16))
    done = now()
    assert visited == 61440
    tiles += visited
    print("NRESUME1", s, done, admit, previous, flush=True)
    record["completions"].append([s, admit, submit, done, tiles])
    progress(1000)


with open("input.nif1", "xb") as wire:
    while True:
        if pending is not None:
            wait = max(0, pending["due_ns"] - now()) / 1e9
            if not select.select([0], [], [], wait)[0]:
                finish(pending["seq"])
                pending = None
        raw = sys.stdin.buffer.readline(100)
        seen = now()
        if not raw:
            break
        assert raw.endswith(b"\n") and raw.startswith(b"NIF1 ")
        stamp, n, duty, trim = map(int, raw.split()[1:])
        assert n == seq + 1 and duty in (0, 1000) and trim in (0, 1)
        assert 0 <= time_ns() // 1_000_000 - stamp < 350
        seq = n
        wire.write(raw)
        record["inputs"].append([seq, seen, duty])
        if duty == 0:
            active = False
            if pending is not None:
                record["cancelled"].append(dict(pending, hold_seq=seq, cancel_ns=now()))
                pending = None
            ack = now()
            print(
                "NDRAIN2",
                seq,
                seen,
                admit,
                submit,
                done,
                ack,
                tiles,
                generation,
                flush=True,
            )
            progress(0)
        elif active:
            progress(duty)
        else:
            active = True
            grants += 1
            if slot == 3 and grants == 2:
                # A revocable 225 ms preparation. The other workers can complete immediately.
                pending = {"seq": seq, "start_ns": seen, "due_ns": seen + 225_000_000}
                progress(duty)
            else:
                finish(seq)

assert not active and pending is None
print("NPIPE1 CLOSED", seen, flush=True)
record.update(tiles=tiles, eof_ns=seen, exit_duty=0, last_sequence=seq)
with open("child.json", "x") as f:
    json.dump(record, f, sort_keys=True, indent=2)
    f.write("\n")
