"""Compile the real COST55 fixture and route its H output through host_report."""

import os
import runpy
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "tools"))
from host_report import timings


def main():
    api = runpy.run_path(str(ROOT / "tools/experiments/gb202/cost55/check.py"))
    root = api["ROOT"]
    assert root == ROOT
    for sanitize in (False, True):
        if sanitize:
            os.environ["COST55_SANITIZE"] = "1"
        else:
            os.environ.pop("COST55_SANITIZE", None)
        with tempfile.TemporaryDirectory(prefix="cost55.", dir=root / "build") as tmp:
            work = Path(tmp)
            api["prepare"](work)
            binary = api["compile_candidate"](work, "candidate")
            digest = api["sha"](binary)
            plain = api["run_raw"](binary, "C")
            api["validate_c"](plain)
            host = api["run_raw"](binary, "H")
            api["validate_h"](host)
            api["require"](api["sha"](binary) == digest, "COST55 binary changed")
            profile, records, role = timings(host.stdout.encode(), 384, expected="HOSTMARKS47")
            assert role == "HOSTMARKS47"
            assert profile["measured"] == 128 and profile["event_samples"] == 0
            assert [(g["count"], g["gap_count"]) for g in profile["groups"]] == [(126, 125), (2, 2)]
            assert all(g["mean_stream_us"] is None for g in profile["groups"])
            assert all(not line.startswith("NHOSTMARKS47") for line in records)
            print("COST55", "sanitize" if sanitize else "normal", "C and H PASS",
                  profile["measured"], len(records))


if __name__ == "__main__":
    main()
