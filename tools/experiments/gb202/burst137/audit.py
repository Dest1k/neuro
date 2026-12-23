# SPDX-License-Identifier: MIT
"""Existing SDK audit for a local, trusted build. Never starts the probe."""
import json
from pathlib import Path
import runpy
import sys

root = Path(__file__).resolve().parents[4]
build, sysroot = map(Path, sys.argv[1:3])
name = "cut138" if sys.argv[3:] == ["cut138"] else "burst137"
if len(sys.argv) != 3 and name != "cut138":
    raise ValueError("unknown probe")
check = runpy.run_path(str(root / "tools/check_sm120_kit.py"))["check"]
# Private copy of the checker module. Select just our native CUDA executable.
check.__globals__.update(CUDA=(name,), HOST=())
binary = build / name
if b"BUFFER17_FAULT" in binary.read_bytes():
    raise ValueError("host model linked into GPU target")
cuobjdump = sysroot / "usr/local/cuda-13.0/bin/cuobjdump"
print(json.dumps(check(build, sysroot, cuobjdump), sort_keys=True))
