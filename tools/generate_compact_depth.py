#!/usr/bin/env python3
"""Reproduce the fixed test.15 arithmetic probe without altering the worker.

Emit one CUDA translation unit. Never compile, run or access a GPU here.
"""

import hashlib
from pathlib import Path
import re
import sys


HERE = Path(__file__).resolve().parent
EXPECTED = "64382dad382d906c8b9fb0327406bb28b88dfa9b46f0e435de09c5d5f008b828"


def source():
    lane = (HERE.parent / "native/cuda/fullk_lane.cuh").read_text(encoding="utf-8")
    # Keep the original specialization in fullk_kernel.cu as the control.
    # Instantiate a private copy with a variable row stride and step count.
    lane = lane.replace("template<int Rows, int Cols>", "template<int D,int Rows,int Cols>")
    lane = lane.replace("lanek_stage<Rows, Cols>", "lanek_stage<D,Rows,Cols>")
    lane = lane.replace("template<int Rows = 128", "template<int D, int Rows = 128")
    lane = lane.replace("static_assert(inner == 4096 && rank == 128 && milestones == 32);",
                        "static_assert(D % 128 == 0 && rank == 128);")
    lane = re.sub(r"\binner\b", "D", lane)
    lane = re.sub(r"\bmilestones\b", "(D/128)", lane)
    lane = lane.replace("lanek_", "depth_").replace("fullk_kernel_lane", "fullk_depth")
    template = (HERE / "compact_depth.cu.in").read_text(encoding="utf-8")
    data = template.replace("// @expanded-lane@", lane).rstrip().encode("utf-8")
    if hashlib.sha256(data).hexdigest() != EXPECTED:
        raise ValueError("depth probe changed, use the revision in docs/compact-screening.md")
    return data


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: generate_compact_depth.py NEW_OUTPUT.cu")
    data = source()
    with open(sys.argv[1], "xb") as output:
        output.write(data)
