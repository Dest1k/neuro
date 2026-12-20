# SPDX-License-Identifier: MIT
"""Compile the SM120 variants offline and check the extracted packed apply on CPU."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
NATIVE = HERE.parents[3] / "native"
SOURCE = Path("native/cuda/noise_fuse.cu")
MACRO = "NEURO_EMPTYQUAD94"


def run(*args):
    p = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if p.returncode:
        raise RuntimeError(p.stdout)
    return p.stdout


def bodies(path):
    data = path.read_bytes()
    text = run("readelf", "-SW", path)
    result = {}
    for symbol, offset, length in re.findall(
        r"(\.text\.\S+)\s+PROGBITS\s+\S+\s+([0-9a-f]+)\s+([0-9a-f]+)", text
    ):
        start, size = int(offset, 16), int(length, 16)
        assert 0 < size <= len(data) - start and symbol not in result
        result[symbol] = data[start:start + size]
    assert len(result) == 8
    return result


def build(width, mode):
    nvcc = os.environ.get("NVCC", "nvcc")
    flags = ["-ccbin", os.environ.get("CXX", "g++"), "-std=c++17", "-O3", "-DNDEBUG",
             "-arch=sm_120", "-I", NATIVE / "include", "-I", NATIVE / "cuda"]
    if width == 2:
        flags.append("-DNEURO_FUSEWIDTH38=1")
    if mode in ("0", "1"):
        flags.append("-D" + MACRO + "=" + mode)
    cubin = Path(f"{width}-{mode}.cubin")
    log = run(nvcc, *flags, "-Xptxas=-O3,-v", "--cubin", SOURCE, "-o", cubin)
    code = bodies(cubin)
    symbol, = [name for name in code if f"fuse_apply_quad_kernelILi{width}E11CompactRowsLb1" in name]
    stats = log.split("Function properties for " + symbol[len(".text."):])[1].splitlines()
    assert stats[1].strip() == "0 bytes stack frame, 0 bytes spill stores, 0 bytes spill loads"
    assert re.search(r"used 1 barriers?, 512 bytes smem", stats[2])
    regs = re.search(r"Used (\d+) registers", stats[2])[1]
    print(f"S{width} {mode} registers={regs} code_bytes={len(code[symbol])}", flush=True)
    return symbol, code, cubin.read_bytes()


def host(width):
    # Compare preprocessor tokens without line records and whitespace-only lines.
    cxx = os.environ.get("CXX", "g++")
    cpu = os.environ.get("HOST_CXX", cxx)
    for mode in ("stock", "absent", "0", "1"):
        flags = [f"-D{MACRO}={mode}"] if mode in ("0", "1") else []
        inc = "stock.inc" if mode == "stock" else "apply.inc"
        pp = run(cpu, "-E", "-P", "-x", "c++", *flags, inc)
        tokens = [line for line in pp.splitlines() if line.strip()]
        if mode == "stock":
            stock = tokens
        else:
            assert (tokens == stock) == (mode != "1")
    extra = []
    if os.environ.get("SANITIZE") == "1":
        extra = ["-fsanitize=address,undefined", "-fno-sanitize-recover=all",
                 "-fno-omit-frame-pointer", "-no-pie"]
    run(cpu, "-std=c++17", "-O2", "-Wall", "-Wextra", "-Werror", "-Wno-unknown-pragmas",
        "-fno-strict-aliasing", f"-DWIDTH={width}", f"-D{MACRO}=1", *extra, "-I.", HERE / "host.cpp", "-o", "host")
    print(run("timeout", "60s", "./host"), end="", flush=True)


def extract(path):
    src = SOURCE.read_text()
    start = src.index("// b contains four")
    end = src.index("\n}  // namespace", start)
    body = src[start:end]
    assert body.count("unsigned quad_noise_add(") == 1
    # Count calls in the CPU model only.
    body = body.replace("unsigned quad_noise_add(unsigned a, unsigned b) {",
                        "unsigned quad_noise_add(unsigned a, unsigned b) { ++adds;")
    assert body.count("++adds;") == 1
    Path(path).write_text(body)


def check():
    SOURCE.parent.mkdir(parents=True)
    shutil.copyfile(NATIVE / "cuda" / SOURCE.name, SOURCE)
    extract("stock.inc")
    old = {w: build(w, "stock") for w in (4, 2)}
    run("patch", "--batch", "--forward", "--fuzz=0", "-p1", "-i", HERE / "emptyquad94.patch")
    extract("apply.inc")
    layout = (NATIVE / "cuda/compact_layout.cuh").read_text()
    Path("layout.inc").write_text(layout[layout.index("namespace neuro::compact"):])
    src = SOURCE.read_text()
    start = src.index("#if defined(NEURO_EMPTYQUAD94)")
    Path("valid.inc").write_text(src[start:src.index("// b contains four", start)])
    for bad in ("01", "2", "typo", "true", "-1", "2-1", "1U", "(1)", "0 && typo", "0+1", ""):
        p = subprocess.run([os.environ.get("CXX", "g++"), "-std=c++17", "-fsyntax-only", "-x", "c++",
                            "-D" + MACRO + "=" + bad, "valid.inc"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        assert p.returncode and b"NEURO_EMPTYQUAD94 must be exactly 0 or 1" in p.stderr, bad
    for width in (4, 2):
        assert old[width] == build(width, "absent") == build(width, "0")
        target, original, _ = old[width]
        name, enabled, _ = build(width, "1")
        assert name == target and enabled.keys() == original.keys()
        assert [k for k in original if original[k] != enabled[k]] == [target]
        host(width)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Python assertions required")
    os.environ["CUDA_VISIBLE_DEVICES"] = ""
    with tempfile.TemporaryDirectory() as work:
        os.chdir(work)
        check()
