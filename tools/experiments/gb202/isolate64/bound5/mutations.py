"""Offline damage tests only. Never spawn the guest or a clock writer."""

import re
import sys
from pathlib import Path

from review import TTL, require, verify


def change(data, field, value):
    out, n = re.subn(
        rb"\b" + field + rb"=-?\d+", field + b"=" + str(value).encode(), data, count=1
    )
    require(n == 1 and out != data, "mutation not applied")
    return out


def reject(data):
    try:
        verify(data)
    except ValueError:
        return
    raise RuntimeError("mutation accepted")


def check(data):
    report = verify(data)
    first = report["first_ns"]
    limit = first + TTL
    errors = [
        data + data,
        data.split(b"RECONCILE")[0],
        data.replace(b"RUN audit", b"RUN restore", 1),
        data.replace(b"RUN audit", b"RUN audit\nRUN audit", 1),
        data.replace(b"SYNC after b false", b"SYNC after b true"),
        data.replace(b"masked=6", b"masked=5", 1),
    ]
    for field, value in {
        b"first": first + 1,
        b"deadline": limit + 1,
        b"received": first - 1,
        b"frames": 3,
        b"eof": 0,
        b"spent": 0,
        b"exact_args": 0,
        b"effects_seen": 2,
        b"dispatch": limit,
        b"effect_exit": limit,
        b"writer_rc": 0,
        b"full_ns": 1,
        b"reaped": limit - 1,
        b"blocked": 0,
        b"expired": 0,
        b"cutoff": limit - 1,
        b"accepted": 1,
        b"audit_writes": 1,
        b"retry": 1,
        b"gpu": 1,
        b"utc": 1,
        b"old_verified": 1,
        b"stamp_span_ns": 500000,
        b"elapsed_after_kill_ns": 10**10,
    }.items():
        errors.append(change(data, field, value))
    if report["case"] == "stall":
        for field, value in (
            (b"child", 2),
            (b"channel", 999999),
            (b"wall_step_s", 0),
            (b"wall_step_s", 3),
            (b"inner", limit),
            (b"fourth", limit),
            (b"delivered", limit),
        ):
            errors.append(change(data, field, value))
    else:
        errors.append(change(data, b"inner", limit - 1))
    for sample in errors:
        require(sample != data, "mutation not applied")
        reject(sample)
    return len(errors)


def boundary():
    # An offline test of the exact last expression. No claim about runtime.
    here = Path(__file__).resolve().parent
    require(
        "w.accepted=valid&&w.decision>=w.read_done&&w.decision<w.deadline;"
        in (here / "watch.inc").read_text(),
        "receiver predicate changed",
    )
    for valid, elapsed, want in (
        (True, TTL - 1, True),
        (True, TTL, False),
        (True, TTL + 1, False),
        (False, TTL - 1, False),
        (True, TTL - 3, False),
    ):
        read_done = TTL - 2
        require((valid and elapsed >= read_done and elapsed < TTL) == want, "boundary")


if __name__ == "__main__":
    boundary()
    cases = [Path(p).read_bytes() for p in sys.argv[1:]]
    require([verify(d)["case"] for d in cases] == ["fresh", "stall"], "expected pair")
    print("boundary=5 rejected=", sum(map(check, cases)))
