# SPDX-License-Identifier: MIT
"""Check whether changing only max_attempts preserves the measured ledger format."""
import subprocess
import tempfile
from pathlib import Path

BASE = "c5f35f78398722d74835479b75bac818553f6c62"
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def main():
    dep = ROOT / "upstream/blake3"
    if git("rev-parse", BASE + ":upstream/blake3") != git("-C", str(dep), "rev-parse", "HEAD"):
        raise RuntimeError("expected the pinned blake3 headers")
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for name in git("ls-tree", "-r", "--name-only", BASE, "native/include/neuro",
                        "native/host/miner_ledger.cpp").decode().splitlines():
            dest = work / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(git("show", BASE + ":" + name))
        limit = work / "native/include/neuro/pearl_input.hpp"
        original = limit.read_text()
        key = "std::uint32_t max_attempts = 64;"
        if original.count(key) != 1:
            raise RuntimeError("unexpected baseline")
        tables = {}
        for n in (64, 32):
            limit.write_text(original.replace(key, key.replace("64", str(n))))
            exe = work / "size"
            subprocess.run(["g++", "-std=c++17", "-O2", "-Wno-subobject-linkage", "-ffunction-sections", "-fdata-sections",
                            "-Wl,--gc-sections", "-I", work / "native/include", "-I", work / "native/host",
                            "-I", dep / "c", HERE / "probe.cpp", "-o", exe], cwd=work, check=True)
            rows = subprocess.check_output([exe], cwd=work, text=True).splitlines()
            tables[n] = [tuple(map(int, row.split())) for row in rows]
            print(n, tables[n])
        if any(len(rows) != 3 for rows in tables.values()):
            raise ValueError("unexpected row count")
        for i in range(3):
            idx, hot, cold = tables[64][i]
            other, hot32, cold32 = tables[32][i]
            if not (idx == other == i and hot - hot32 == i * 32 * 18 and cold == cold32):
                raise ValueError("unexpected serialization difference")


if __name__ == "__main__":
    main()
