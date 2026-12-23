# SPDX-License-Identifier: MIT
"""Offline comparison of an independently replayed archive and diagnostic slices."""
from pathlib import Path
import hashlib
import json
import sys

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here), str(here.parent / "live19")]
from counter_bounds import counter_bounds
from measure_steady import measure_steady
from report import report
from steady_rows import steady_rows


def verified_bytes(path, expected):
    if path.is_symlink() or path.stat().st_size > 16 << 20:
        raise ValueError("unexpected worker artifact")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("worker artifact digest mismatch")
    return data


def minute(root, profile=False):
    binding = json.loads((root / "preserved/wstop.json").read_bytes())
    worker = root / "worker-preserved"
    meta = json.loads(verified_bytes(worker / "result.json", binding["sha256"]))
    if meta["output_sha256"] != binding["output_sha256"]:
        raise ValueError("outputs belong to another run")
    progress = {}
    for key, sha in meta["output_sha256"].items():
        if key not in ("0", "1", "2", "3"):
            raise ValueError("invalid rank")
        raw = verified_bytes(worker / key / "output", sha)
        progress[key] = [tuple(map(int, row.split()[1:])) for row in raw.splitlines()
                         if row.startswith(b"NPROG1 ")]
    period = measure_steady(meta, progress)
    if period is None:
        raise ValueError("no shared minute")
    low, high = period["total_hps"]
    out = dict(image=meta["exe_sha256"], tiles=period["total_tiles"],
               ths=[float(v / 10**12) for v in (low, high)])
    if profile:
        data = report(root)
        warm, hold = meta["phases"][1:3]
        for rank, card in enumerate(data["cards"]):
            key = str(rank)
            a, b = card["first_ns"], card["last_ns"]
            if not period["start_ns"] <= a < b <= period["end_ns"]:
                raise ValueError("cannot place slice within the shared steady minute")
            rows = steady_rows(progress[key], warm["workers"][key]["first_done_ns"],
                               warm["last_ns"], hold["workers"][key]["ack_tiles"])
            lo, hi = counter_bounds(rows, a, b, read_before_stamp=True)
            if not lo <= card["completed"] * 61440 <= hi:
                raise ValueError("issuer disagrees with cumulative work bounds")
            card["bounds_tiles"] = [lo, hi]
        out["profile"] = data
    return out


if __name__ == "__main__":
    result = {"control": minute(Path(sys.argv[1]))}
    if len(sys.argv) == 3:
        result["diagnostic"] = minute(Path(sys.argv[2]), profile=True)
    print(json.dumps(result, indent=2))
