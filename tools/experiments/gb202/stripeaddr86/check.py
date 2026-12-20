"""Reproduce the S2/S4 × address comparison on SM120 without a GPU."""

import csv
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(HERE.parent))
from packbound75.check import run
from reindex76.check import addresses
from sections import sections


def measure():
    os.environ["CUDA_VISIBLE_DEVICES"] = ""
    nvcc = Path(shutil.which("nvcc")).resolve()
    cxx = os.environ.get("CXX", "g++")
    include = str(ROOT / "native/include")
    flags = [
        nvcc,
        "-ccbin",
        cxx,
        "-std=c++17",
        "-arch=sm_120",
        "-O3",
        "-DNDEBUG",
        "-Xptxas=-O3,-v",
        "-I",
        include,
        "-c",
        "fullk_kernel.cu",
        "-o",
        "kernel.o",
    ]
    for name in ("fullk_kernel.cu", "fullk_pipeline.cuh", "fullk_lane.cuh"):
        shutil.copyfile(ROOT / "native/cuda" / name, name)

    def apply(name):
        patch = HERE.parent / name / (name + ".patch")
        run(["patch", "--batch", "--fuzz=0", "-p3", "-i", patch])

    def build(s4, reindex, enable=None, dispatch=False):
        opts = [f"-DNEURO_STRIPE74={s4}", f"-DNEURO_REINDEX76={reindex}"]
        if enable is not None:
            opts.append(f"-DNEURO_STRIPEADDR86={enable}")
        if dispatch:
            opts.append("-DNEURO_GB202GEO1=1")
        log = run(flags + opts)
        if dispatch:
            run(
                [
                    cxx,
                    "-std=c++17",
                    "-O2",
                    "-I",
                    include,
                    "-I",
                    str(nvcc.parents[1] / "include"),
                    f"-DMODE={s4}",
                    "-DNEURO_GB202GEO1=1",
                    HERE.parent / "stripe74/dispatch.cpp",
                    "kernel.o",
                    "-o",
                    "dispatch",
                ]
            )
            assert run(["./dispatch"]).count("grid=") == 4
        run(["cuobjdump", "-xelf", "all", "kernel.o"])
        (cubin,) = Path.cwd().glob("*.cubin")
        width = 4 if s4 else 2
        code = sections(cubin)["stripe4_transcript" if s4 else "transcript"]
        symbol = f"fullk_kernel_laneILi128ELi128ELi1ELb0ELi{width}ELb1ELb1EEE"
        (info,) = [
            f
            for f in log.split("Function properties for ")
            if symbol in f.splitlines()[0]
        ]
        stack, store, load, regs, shared = map(
            int,
            re.search(
                r"(\d+) bytes stack frame, (\d+) bytes spill stores, (\d+) bytes spill loads\n"
                r".*Used (\d+) registers,.* (\d+) bytes smem",
                info,
            ).groups(),
        )
        sass = run(["cuobjdump", "-sass", cubin]).split("Function : ")[1:]
        cubin.unlink()
        (target,) = [f for f in sass if symbol in f.splitlines()[0]]
        other = sorted(f.partition("\n")[2].strip() for f in sass if f != target)
        assert len(other) == 5
        ops = re.findall(r"/\*[0-9a-f]+\*/\s+(?:@!?\w+\s+)?([A-Z0-9]+)", target)
        assert ops.count("IMMA") == 128
        return (
            width,
            regs,
            stack,
            store,
            load,
            shared,
            ops.count("STL"),
            ops.count("LDL"),
            ops.count("IMMA"),
            code["size"],
            code["sha256"],
        ), other

    apply("stripe74")
    apply("reindex76")
    pairs = ((0, 0), (0, 1), (1, 0), (1, 1))
    original = {pair: build(*pair) for pair in pairs}
    apply("stripeaddr86")
    for bad in ("01", "2", "typo", "-1", "true", "1U", "2-1"):
        p = subprocess.run(
            flags + ["-DNEURO_STRIPEADDR86=" + bad],
            capture_output=True,
            text=True,
            check=False,
        )
        if not p.returncode or "NEURO_STRIPEADDR86 must be exactly" not in p.stderr:
            raise RuntimeError(f"expected literal rejection for {bad}")
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(
        (
            "flags",
            "stripe",
            "regs",
            "stack_B",
            "spill_store_B",
            "spill_load_B",
            "ptxas_shared_B",
            "STL",
            "LDL",
            "IMMA",
            "code_B",
            "sha256",
        )
    )
    for s4, reindex in pairs:
        old = original[s4, reindex]
        assert build(s4, reindex) == build(s4, reindex, 0) == old
        active = build(s4, reindex, 1)
        if s4 and reindex:
            assert old == original[1, 0] and active[0][-1] != old[0][-1]
        else:
            assert active == old
        assert active[1] == original[0, 0][1]
        enabled = s4 and reindex
        assert build(s4, reindex, enabled, dispatch=True) == active
        writer.writerow((f"S{s4}R{reindex}A{enabled}", *active[0]))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("checks require Python assertions")
    addresses()
    run([sys.executable, "-IBS", HERE.parent / "check_stripes.py"])
    with tempfile.TemporaryDirectory() as work:
        os.chdir(work)
        measure()
