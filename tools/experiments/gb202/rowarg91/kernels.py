# SPDX-License-Identifier: MIT
"""Compare compiled kernels in the two SM120 objects extracted by check.sh."""

import re
import subprocess
from pathlib import Path


def kernels(tag):
    path = Path(f"{tag}.1.sm_120.cubin")
    data = path.read_bytes()
    sections = subprocess.check_output(
        ["readelf", "-SW", path], stderr=subprocess.DEVNULL, text=True
    )
    fields = re.findall(r"(\.text\.\S+)\s+PROGBITS\s+\S+\s+(\S+)\s+(\S+)", sections)
    result = {}
    for symbol, offset, length in fields:
        start, size = int(offset, 16), int(length, 16)
        assert symbol not in result and 0 < size <= len(data) - start
        result[symbol] = data[start : start + size]
    return result


before, after = kernels("stock"), kernels("on")
assert len(before) == 8 and len(after) == 9
assert all(after.get(name) == code for name, code in before.items())
(added,) = after.keys() - before.keys()
assert "fuse_uniform_row_kernel" in added
print("PASS eight unchanged kernel bodies and one new entry")
