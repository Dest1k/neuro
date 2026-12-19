"""Reject altered captures in memory, without running any workload."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from capture import verify
from run import CASES, CHECKS, MODES


def check(root, mode, case):
    r = json.loads((root / "result.json").read_bytes())
    raw = (root / "events.log").read_bytes()
    verify(r, raw, mode, case)
    changes = []
    for field in (
        "foreign",
        "forced_calls",
        "admit_calls",
        "tiles",
        "jobs",
        "injected",
        "errors",
        "fatal",
        "calls",
        "acks",
        "calls_at_ack",
        "cancelled",
    ):
        changes.append(({**r, field: r[field] + 1}, raw))
    for field in (
        "claim_begin",
        "file_entry",
        "file_start",
        "claim_end",
        "file_return",
        "dir_entry",
        "dir_return",
        "failure",
        "received3",
        "final_admit",
    ):
        if r[field]:
            changes.append(({**r, field: 0}, raw))
    if r["acks"]:
        for index, value in [(6, b"1"), (7, b"0"), (8, b"0" * 32)]:
            lines = raw.splitlines()
            parts = lines[2].split()
            parts[index] = value
            lines[2] = b" ".join(parts)
            changes.append((r, b"\n".join(lines) + b"\n"))
    changes.append((r, raw[:-1]))
    for idx, (data, wire) in enumerate(changes):
        try:
            verify(data, wire, mode, case)
        except ValueError:
            continue
        raise RuntimeError(f"accepted damage {case} {mode} {idx}")
    return len(changes)


if __name__ == "__main__":
    paired, checks = map(Path, sys.argv[1:])
    count = sum(
        check(paired / "0" / f"{case}-{mode}", mode, case)
        for case in (*CASES, "slow")
        for mode in MODES
    )
    count += sum(check(checks / "0" / case, "on", case) for case in CHECKS)
    print("rejected", count)
