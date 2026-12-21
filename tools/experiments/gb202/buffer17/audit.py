# SPDX-License-Identifier: MIT
"""Existing SDK audit for a local, trusted build. Never starts the probe."""
import json
from pathlib import Path
import runpy
import sys

root = Path(__file__).resolve().parents[4]
build, sysroot = map(Path, sys.argv[1:])
check = runpy.run_path(str(root / "tools/check_sm120_kit.py"))["check"]
# Private copy of the checker module. Select just our native CUDA executable.
check.__globals__.update(CUDA=("buffer17",), HOST=())
binary = build / "buffer17"
if b"BUFFER17_FAULT" in binary.read_bytes():
    raise ValueError("host model linked into GPU target")
cuobjdump = sysroot / "usr/local/cuda-13.0/bin/cuobjdump"
print(json.dumps(check(build, sysroot, cuobjdump), sort_keys=True))
