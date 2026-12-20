# SPDX-License-Identifier: MIT
"""Run the compact probe control flow against a CPU stand-in, without CUDA."""
from pathlib import Path
import json
import os
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
PROBE = Path("native/cuda/noise_probe.cu")
MACRO = "NEURO_DENSITY95"
MAPS = {
    "one": [1535] * 64,
    "spread": [4 * i + i % 4 for i in range(64)],
    "mixed": [0, 0, 1, 3, 4, 5, 6, 8] * 8,
}


def build(mode):
    src = PROBE.read_text()

    def part(start, end):
        first = src.index(start)
        return src[first:src.index(end, first)]

    header = part("#if defined(NEURO_DENSITY95)", "void check_cuda(") if mode != "stock" else "namespace {\n"
    check = part("constexpr int compact_repeats", "int check_shape(")
    compact = part("int check_shape(", "double cpu_fuse_seconds(").split("\n}\n", 1)[1]
    report = part("        double compact_seconds", "        if (!timing)").replace("std::cout", "out")
    wrapper = """
int exercise(bool time_compact, std::ostream& out) {
    constexpr int device = 0;
    constexpr bool compact = true, tall = false;
"""
    Path("probe.inc").write_text(
        header + part("void compare_bytes(", "constexpr int compact_repeats") + check +
        compact + wrapper + report + "    return 0;\n}\n}\n"
    )
    flags = ["-D" + MACRO + "=" + mode] if mode in ("0", "1") else []
    if os.environ.get("SANITIZE") == "1":
        flags += ["-fsanitize=address,undefined", "-fno-sanitize-recover=all", "-no-pie"]
    subprocess.run([os.environ.get("CXX", "g++"), "-std=c++17", "-Wall", "-Wextra", "-Werror",
                    "-O2", "-I.", *flags, HERE / "control.cpp", "-o", "control"], check=True)


def exercise(target, rows, mode="normal", error=None):
    data = " ".join(map(str, rows[:1] + rows[:8] + rows))
    p = subprocess.run(["./control", mode, str(target)], input=data, capture_output=True,
                       text=True, timeout=30)
    if error:
        assert p.returncode == 2 and error in p.stderr and not p.stdout, (mode, p.stderr)
    elif mode == "plain":
        assert not p.returncode and not p.stdout, p.stderr
    else:
        assert not p.returncode, p.stderr
        row = json.loads(p.stdout)
        assert row["cpu_control_fixture"] and row["mode"] == "time-compact"
        assert row["status"] == "PASS" and row["exact"] and row["compared"] == 8 * 1536 * 4096
        assert row["warmup_fuse_calls"] == 1 and row["timed_fuse_calls"] == 64
        assert row["post_interval_verified"] and row["post_interval_a_bytes"] == 1536 * 4096
        assert row["elapsed_seconds"] == 0.001 and f"attempt {target} " in row["workload"]
        if target == 63:
            assert row["attempt_index"] == target
            assert row["nonempty_quads"] == len({r // 4 for r in rows})
        else:
            assert "nonempty_quads" not in row and "attempt_index" not in row
        return p.stdout


def check():
    PROBE.parent.mkdir(parents=True)
    shutil.copyfile(HERE.parents[3] / PROBE, PROBE)
    build("stock")
    baseline = exercise(7, MAPS["mixed"])
    subprocess.run(["patch", "--batch", "--forward", "--fuzz=0", "-p1",
                    "-i", HERE / "density95.patch"], check=True)
    faults = {"pairs": "packed index bytes", "tail": "trailing scratch mismatch",
              "output": "post-interval compact noisy A packed mismatch",
              "launch": "timed compact packed fuse", "create": "cudaEventCreate",
              "zero": "invalid compact CUDA event interval", "nan": "invalid compact CUDA event interval"}
    for mode in ("absent", "0", "1"):
        target = 63 if mode == "1" else 7
        build(mode)
        exercise(target, MAPS["mixed"], "plain")
        for rows in MAPS.values():
            report = exercise(target, rows)
            if target == 7:
                assert report == baseline
        for fault, error in faults.items():
            exercise(target, MAPS["mixed"], fault, error)
        print(f"CPU only: {mode}, attempt {target}, {len(MAPS)} maps, untimed, {len(faults)} faults")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Python assertions required")
    with tempfile.TemporaryDirectory() as work:
        os.chdir(work)
        check()
