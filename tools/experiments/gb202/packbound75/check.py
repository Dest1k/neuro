#!/usr/bin/env python3
"""Offline SM120 full-K comparison. Only the matching packed entry may change."""
import csv
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(HERE.parent))
from sections import sections  # noqa: E402

KERNEL = "fullk_kernel_laneILi128ELi128ELi1ELb0ELi2ELb1ELb1EEE"
BOUND = re.compile(r"^\.entry [^\n]*" + KERNEL + r"[^\n]*\n[^{}]*?^\.maxntid 128\n\.minnctapersm ([23])$", re.M)
FIELDS = ("frontend", "assembler", "regs", "stack_B", "spill_store_B", "spill_load_B",
          "ptxas_shared_B", "STL", "LDL", "IMMA", "code_B", "sha256")


def run(args, *, negative=False):
    result = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if negative:
        if result.returncode == 0 or "NEURO_PACKBOUND75 must be exactly" not in result.stdout:
            raise RuntimeError(f"expected literal rejection for {args}")
    elif result.returncode:
        raise RuntimeError(result.stdout)
    return result.stdout


def assemble(ptx, front, requested):
    match, = BOUND.finditer(ptx)
    assert int(match[1]) == front
    adjusted = ptx[:match.start(1)] + str(requested) + ptx[match.end(1):]
    assert sum(a != b for a, b in zip(ptx, adjusted, strict=True)) == int(front != requested)
    Path("unit.ptx").write_text(adjusted)
    log = run(["ptxas", "-v", "-O3", "-arch=sm_120", "unit.ptx", "-o", "unit.cubin"])
    kernel, = [s for s in log.split("Function properties for ") if KERNEL in s.splitlines()[0]]
    stack, store, load, regs, shared = map(int, re.search(
        r"(\d+) bytes stack frame, (\d+) bytes spill stores, (\d+) bytes spill loads\n"
        r".*Used (\d+) registers,.* (\d+) bytes smem", kernel).groups())
    code = sections(Path("unit.cubin"))["transcript"]
    sass = run(["cuobjdump", "-sass", "unit.cubin"]).split("Function : ")[1:]
    body, = [s for s in sass if KERNEL in s.splitlines()[0]]
    others = sorted(s.partition("\n")[2].strip() for s in sass if s != body)
    assert len(others) == 5
    ops = re.findall(r"/\*[0-9a-f]+\*/\s+(?:@!?\w+\s+)?([A-Z0-9]+)", body)
    assert ops.count("IMMA") == 128
    return (front, requested, regs, stack, store, load, shared, ops.count("STL"),
            ops.count("LDL"), ops.count("IMMA"), code["size"], code["sha256"]), others


def measure():
    os.environ["CUDA_VISIBLE_DEVICES"] = ""
    for name in ("fullk_kernel.cu", "fullk_lane.cuh", "fullk_pipeline.cuh"):
        shutil.copyfile(ROOT / "native/cuda" / name, name)
    flags = ["nvcc", "-ccbin", os.environ.get("CXX", "g++"), "-std=c++17",
             "-arch=sm_120", "-O3", "-DNDEBUG", "-I", str(ROOT / "native/include"),
             "--ptx", "fullk_kernel.cu", "-o", "unit.ptx"]

    def compile_ptx(value=None, negative=False):
        option = [] if value is None else ["-DNEURO_PACKBOUND75=" + value]
        run(flags + option, negative=negative)
        if not negative:
            return Path("unit.ptx").read_text()

    base, unchanged = assemble(compile_ptx(), 3, 3)
    run(["patch", "--batch", "--fuzz=0", "-p3", "-i", str(HERE / "packbound75.patch")])
    for bad in ("01", "2", "typo", "-1", "true"):
        compile_ptx(bad, negative=True)
    assert assemble(compile_ptx(), 3, 3) == (base, unchanged)
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(FIELDS)
    for front in (3, 2):
        ptx = compile_ptx(str(3 - front))
        for requested in (3, 2):
            row, others = assemble(ptx, front, requested)
            assert others == unchanged
            if front == requested == 3:
                assert row == base
            writer.writerow(row)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("checks require Python assertions")
    with tempfile.TemporaryDirectory() as work:
        os.chdir(work)
        measure()
