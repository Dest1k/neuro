"""Fault injection in memory on a saved pair. Never alter the measurements."""

import copy
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import capture


def check(path, scenario, mode):
    root = path / "0" / f"{scenario}-{mode}"
    r = json.loads((root / "result.json").read_bytes())
    raw = (root / "events.log").read_bytes()
    capture.verify(r, raw, mode, scenario)
    damaged = []
    for field in (
        "forced_calls",
        "admit_calls",
        "tiles",
        "calls_at_ack",
        "series",
        "next_index",
        "cancelled",
    ):
        case = copy.deepcopy(r)
        case[field] += 1
        damaged.append((case, raw))
    for field in (
        "success",
        "rewrites",
        "retry_out",
        "poll_in",
        "file_out",
        "early_empty",
        "early_grant",
        "early_data",
        "fresh_in",
        "fresh_out",
        "fresh_empty",
        "fresh_data",
        "fresh_grant",
        "final_empty",
        "final_data",
        "retry_empty",
        "retry_data",
    ):
        case = copy.deepcopy(r)
        case["edges"][-1][field] ^= 1
        if field in ("poll_in", "file_out", "retry_out", "fresh_in", "fresh_out"):
            case["edges"][-1][field] = 0 if r["edges"][-1][field] else 1
        damaged.append((case, raw))
    case = copy.deepcopy(r)
    case["edges"][-1]["final_in"] = 1
    damaged.append((case, raw))
    if scenario != "continuous":
        case = copy.deepcopy(r)
        case["grant4"] = case["edges"][-1]["cancel_in"]
        damaged.append((case, raw))
        lines = raw.splitlines()
        for idx, value in ((6, b"1"), (7, b"0"), (8, b"0" * 32)):
            tokens = lines[2].split()
            tokens[idx] = value
            damaged.append(
                (r, b"\n".join([*lines[:2], b" ".join(tokens), lines[-1], b""]))
            )
    damaged.append((r, raw[:-1]))
    for idx, (case, events) in enumerate(damaged):
        try:
            capture.verify(case, events, mode, scenario)
        except ValueError:
            continue
        raise RuntimeError(f"accepted damage in {mode} {scenario} {idx}")
    return len(damaged)


if __name__ == "__main__":
    print(
        "rejected",
        sum(
            check(Path(sys.argv[1]), s, m)
            for s in capture.COUNTS
            for m in capture.MODES
        ),
    )
