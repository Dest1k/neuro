# SPDX-License-Identifier: MIT
"""Offline invariants for a full fresh isolation read, never an admission oracle."""
from dataclasses import dataclass

MS = 1_000_000
REQUIRED_CHECKS = ("rules", "authorization", "gateway", "recovery", "contexts", "delivery")


@dataclass(frozen=True)
class Snapshot:
    generation: int
    started_ns: int
    completed_ns: int
    fingerprint: str
    full: bool = True


def resume_ready(snapshot, *, now_ns, ready_ns, generation, current_fingerprint,
                 checks, fresh_limit_ns=180 * MS, publish_limit_ns=200 * MS,
                 ttl_ns=350 * MS):
    if not isinstance(snapshot, Snapshot):
        raise ValueError("invalid snapshot")
    if (type(now_ns) is not int or type(ready_ns) is not int
            or now_ns < 0 or ready_ns < 0 or now_ns < ready_ns
            or now_ns < snapshot.completed_ns or ready_ns < snapshot.completed_ns):
        raise ValueError("invalid publication time")
    if (type(generation) is not int or generation != snapshot.generation
            or snapshot.started_ns < 0 or snapshot.started_ns > snapshot.completed_ns):
        raise ValueError("invalid generation")
    if (not isinstance(snapshot.fingerprint, str) or not snapshot.fingerprint.strip()
            or not isinstance(current_fingerprint, str) or not current_fingerprint.strip()):
        return False
    if not snapshot.full or current_fingerprint != snapshot.fingerprint:
        return False
    if any(checks.get(name) is not True for name in REQUIRED_CHECKS):
        return False
    if now_ns - snapshot.started_ns > fresh_limit_ns:
        return False
    if now_ns - ready_ns > publish_limit_ns:
        return False
    return now_ns - snapshot.completed_ns <= ttl_ns
