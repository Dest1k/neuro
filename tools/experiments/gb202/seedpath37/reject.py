"""Negative controls for an existing capture. Never run a probe or modify the evidence."""

import copy
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from measure import verify


def check(path, scenario):
    root = path / "0" / (scenario + "-seed")
    record = json.loads((root / "result.json").read_bytes())
    raw = (root / "events.log").read_bytes()
    verify(record, raw, "seed", scenario)
    tests = []
    for key in (
        "forced_calls",
        "admit_calls",
        "tiles",
        "calls_at_ack",
        "series",
        "next_index",
        "cancelled",
    ):
        case = copy.deepcopy(record)
        case[key] += 1
        tests.append((case, raw))
    for key in ("success", "denied", "rewrites", "retry_out", "poll_in", "file_out"):
        case = copy.deepcopy(record)
        case["edges"][-1][key] = 0
        tests.append((case, raw))
    case = copy.deepcopy(record)
    case["grant4"] = case["edges"][-1]["cancel_in"]
    tests.append((case, raw))
    fields = raw.splitlines()
    for idx, value in [(6, b"1"), (7, b"0"), (8, b"0" * 32)]:
        tokens = fields[2].split()
        tokens[idx] = value
        tests.append(
            (record, b"\n".join([*fields[:2], b" ".join(tokens), fields[-1], b""]))
        )
    tests.append((record, raw[:-1]))
    for n, (case, events) in enumerate(tests):
        try:
            verify(case, events, "seed", scenario)
        except ValueError:
            continue
        raise RuntimeError(f"accepted damaged {scenario} record {n}")
    return len(tests)


if __name__ == "__main__":
    main, late = map(Path, sys.argv[1:])
    print(
        "rejected", check(main, "first") + check(main, "repeat") + check(late, "late")
    )
