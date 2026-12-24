# SPDX-License-Identifier: MIT
"""Offline invariants for a full fresh isolation read, never an admission oracle."""
from dataclasses import dataclass

MS = 1_000_000
REQUIRED_CHECKS = ("rules", "authorization", "gateway", "recovery", "contexts", "delivery")


@dataclass(frozen=True)
class Snapshot:
    generation: int
    fresh_enter_ns: int
    fresh_end_ns: int | None
    after_fresh_end_ns: int | None
    fingerprint: str
    full: bool = True


def resume_ready(snapshot, *, ranks, writes, frame_begin_ns, fresh_begin_ns,
                 ready_ns, hold_begin_ns, until_ns, generation, current_fingerprint,
                 checks, fresh_limit_ns=180 * MS, publish_limit_ns=200 * MS,
                 ttl_ns=350 * MS):
    if not isinstance(snapshot, Snapshot):
        raise ValueError("invalid snapshot")
    if type(generation) is not int or generation != snapshot.generation:
        raise ValueError("invalid generation")
    if (not isinstance(snapshot.fingerprint, str) or not snapshot.fingerprint.strip()
            or not isinstance(current_fingerprint, str) or not current_fingerprint.strip()):
        return False
    if not snapshot.full or current_fingerprint != snapshot.fingerprint:
        return False
    if any(checks.get(name) is not True for name in REQUIRED_CHECKS):
        return False
    if type(ranks) is not tuple or ranks not in (
            ("0",), ("0", "1"), ("0", "1", "2", "3")):
        raise ValueError("unsupported ranks")
    if type(writes) is not dict or tuple(writes) != ranks:
        return False
    if any(type(writes[rank]) not in (list, tuple) or len(writes[rank]) != 2
            for rank in ranks):
        raise ValueError("invalid write bounds")

    boot_times = (snapshot.fresh_enter_ns, snapshot.fresh_end_ns,
                  snapshot.after_fresh_end_ns)
    if any(value is None for value in boot_times):
        return False
    if any(type(value) is not int or value < 0 for value in boot_times):
        raise ValueError("invalid BOOTTIME bounds")
    fresh_enter_ns, fresh_end_ns, after_fresh_end_ns = boot_times
    if not fresh_enter_ns <= fresh_end_ns <= after_fresh_end_ns:
        raise ValueError("invalid fresh read order")
    if type(fresh_limit_ns) is not int or fresh_limit_ns <= 0:
        raise ValueError("invalid fresh limit")
    if after_fresh_end_ns - fresh_enter_ns >= fresh_limit_ns:
        return False

    write_times = [value for rank in ranks for value in writes[rank]]
    perf_times = [frame_begin_ns, fresh_begin_ns, ready_ns, hold_begin_ns,
                  until_ns, *write_times]
    if any(value is None for value in perf_times):
        return False
    if any(type(value) is not int or value < 0 for value in perf_times):
        raise ValueError("invalid perf_counter bounds")
    if not hold_begin_ns <= fresh_begin_ns <= ready_ns <= frame_begin_ns:
        raise ValueError("invalid publication clock order")
    if any(type(limit) is not int or limit <= 0
            for limit in (publish_limit_ns, ttl_ns)):
        raise ValueError("invalid publication limit")

    deadline = min(until_ns, frame_begin_ns + publish_limit_ns,
                   fresh_begin_ns + publish_limit_ns, hold_begin_ns + ttl_ns)
    previous_hi = None
    for rank in ranks:
        lo, hi = writes[rank]
        if ready_ns > lo:
            return False
        if (lo < frame_begin_ns or lo >= deadline or hi < lo or hi >= deadline
                or (previous_hi is not None and lo < previous_hi)):
            return False
        previous_hi = hi
    return True
