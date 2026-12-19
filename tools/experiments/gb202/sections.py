"""Fingerprint packed compact machine code in local SM120 cubins without executing it."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import struct

# The anonymous namespace and the file name change between translation units.
# Match the explicit template arguments, including the old implicit transcript and optional C store.
SYMBOL = re.compile(rb"^\.text\..*fullk_kernel_laneILi128ELi128ELi1ELb0ELi([234])ELb1E(Lb[01]E)?(Lb[01]E)?EEv")


def sections(path):
    data = path.read_bytes()
    if data[:6] != b"\x7fELF\x02\x01" or len(data) < 64 or struct.unpack_from("<H", data, 18)[0] != 190:
        raise ValueError("expected little-endian CUDA ELF64")
    table = struct.unpack_from("<Q", data, 40)[0]
    width, count, strings = struct.unpack_from("<HHH", data, 58)
    if width != 64 or table + width * count > len(data) or not 0 < strings < count:
        raise ValueError("invalid section table")

    def get(index):
        pos, size = struct.unpack_from("<QQ", data, table + index * width + 24)
        if pos + size > len(data) or not size:
            raise ValueError("invalid section bounds")
        return data[pos:pos + size]

    names = get(strings)
    result = {}
    for i in range(count):
        name, kind = struct.unpack_from("<II", data, table + i * width)
        match = SYMBOL.match(names[name:].split(b"\0", 1)[0])
        if kind != 1 or not match:
            continue
        variant = "mma_final_xor" if match[2] == b"Lb0E" else "transcript"
        if match[3] == b"Lb0E":
            variant += "_no_c"
        if match[1] != b"2":
            variant = f"stripe{match[1].decode()}_{variant}"
        if variant in result:
            raise ValueError("duplicate kernel")
        code = get(i)
        result[variant] = dict(size=len(code), sha256=hashlib.sha256(code).hexdigest())
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", type=Path)
    args = parser.parse_args()
    matches = [summary for path in args.files if (summary := sections(path))]
    if not matches:
        parser.error("no matching CUDA kernel")
    print(json.dumps(matches, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
