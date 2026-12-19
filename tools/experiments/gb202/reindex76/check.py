"""REINDEX76. Check the packed S2 fragment addresses and SM120 code offline."""

import csv
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(HERE.parent))
from packbound75.check import FIELDS, assemble, run  # noqa: E402


def addresses():
    # Both address formulas commute with translation by any multiple of 64.
    panel = 256 * 64
    count = 0
    for tid in range(128):
        warp, lane = divmod(tid, 32)
        phase = ((lane >> 1) & 3) * 16
        ar = (warp // 2) * 64 + (lane & 15)
        br = 128 + (warp % 2) * 64 + (lane & 7) + (lane >> 4) * 8
        ao = ar * 64 + (phase ^ ((lane >> 4) * 16))
        bo = br * 64 + (phase ^ (((lane >> 3) & 1) * 16))
        for cur in (0, panel):
            for k in (0, 32):
                for operand, offset in enumerate((ao, bo)):
                    start = cur + operand * 8192
                    for i in range(4):
                        old = cur + (offset ^ k) + i * 1024
                        new = ((cur + offset) ^ k) + i * 1024
                        assert new == old and new % 16 == 0
                        assert start <= new and new + 16 <= start + 8192
                        count += 1
    assert count == 4096


def measure():
    os.environ["CUDA_VISIBLE_DEVICES"] = ""
    for name in ("fullk_kernel.cu", "fullk_lane.cuh", "fullk_pipeline.cuh"):
        shutil.copyfile(ROOT / "native/cuda" / name, name)
    flags = ["nvcc", "-ccbin", os.environ.get("CXX", "g++"), "-std=c++17",
             "-arch=sm_120", "-O3", "-DNDEBUG", "-I", str(ROOT / "native/include"),
             "--ptx", "fullk_kernel.cu", "-o", "unit.ptx"]

    def compile_one(value=None):
        run(flags + ([] if value is None else ["-DNEURO_REINDEX76=" + value]))
        # Require the original block bound, with no change to the generated PTX.
        return assemble(Path("unit.ptx").read_text(), 3, 3)

    control, others = compile_one()
    run(["patch", "--batch", "--fuzz=0", "-p3", "-i", str(HERE / "reindex76.patch")])
    for bad in ("01", "2", "typo", "-1", "true"):
        p = subprocess.run(flags + ["-DNEURO_REINDEX76=" + bad],
                           capture_output=True, text=True)
        if p.returncode == 0 or "NEURO_REINDEX76 must be exactly" not in p.stderr:
            raise RuntimeError(f"expected literal rejection for {bad}")
    assert compile_one() == compile_one("0") == (control, others)
    candidate, rest = compile_one("1")
    assert others == rest
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(("reindex", *FIELDS))
    for mode, row in enumerate((control, candidate)):
        writer.writerow((mode, *row))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("checks require Python assertions")
    addresses()
    with tempfile.TemporaryDirectory() as work:
        os.chdir(work)
        measure()
