"""Compile the pinned PANEL657 Bt staging path with CPU-only mock interfaces."""

import argparse
import hashlib
import os
from pathlib import Path
import re
import subprocess
import tempfile

PIN = "96303478f61144e1fcf6af3aecf32d7e8f05db515a2b27273df6cb7ab488fc9f"
HEADER = "14706697a69b88577d5211deff8255b5b0ee404b2d8f0d76ab973a5563cca042"
HERE = Path(__file__).resolve().parent


def fragments(path):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != PIN:
        raise ValueError("Unexpected mining_cuda.cu SHA256. No code was compiled.")
    source = raw.decode("utf-8")

    def block(signature, end="\n}\n"):
        if source.count(signature) != 1:
            raise ValueError("Ambiguous definition of " + signature)
        begin = source.index(signature)
        return source[begin:source.index(end, begin) + len(end)]

    stage = "".join((
        block("void check(cudaError_t result,"),
        block("struct DrainOnError {", "\n};\n"),
        block("const std::int8_t* prepare_bt_upload("),
        block("void prepare_compact_device("),
    ))
    begin = source.index("#if defined(NEURO_PANEL657)", source.index("static fullk::Result compute_one("))
    guard = source[begin:source.index("#endif\n", begin) + len("#endif\n")]
    if "prepared compact Bt no longer current" not in guard:
        raise ValueError("Missing compute admission check")
    header = path.with_name("mining_cuda.hpp")
    if not header.is_file():
        header = path.parent.parent / "include/neuro/mining_cuda.hpp"
    data = header.read_bytes()
    if hashlib.sha256(data).hexdigest() != HEADER:
        raise ValueError("Unexpected header")
    text = data.decode()
    begin = text.index("struct HostLatency661 {")
    stage += text[begin:text.index("\n};", begin)+3] + "\n"
    stage += block("struct HostLatencyWork661 {", "\n};\n")
    stage += block("void publish_host_latency661(")
    return stage, guard


def run(path):
    stage, guard = fragments(path)
    with tempfile.TemporaryDirectory(dir=HERE) as name:
        work = Path(name)
        (work / "stage.inc").write_text(stage, encoding="utf-8")
        (work / "guard.inc").write_text(guard, encoding="utf-8")
        executable = work / "test"
        subprocess.run(["g++", "-std=c++17", "-Wall", "-Wextra", "-Werror", "-O1",
                        "-DNEURO_PANEL657=1", "-DNEURO_WARM624=1", "-I", name,
                        str(HERE / "panel668.cpp"), "-o", str(executable)],
                       cwd=work, env=dict(os.environ, TMPDIR=name), check=True, timeout=30)
        result = subprocess.run([executable], cwd=work, capture_output=True, text=True, timeout=15)
        if result.returncode or not re.fullmatch(r"NPANEL1 \d+ \d+ \d+\n", result.stderr):
            raise AssertionError((result.returncode, result.stdout, result.stderr))
        print("Source SHA256", PIN)
        print(result.stdout, end="")
        print("PASS exactly one success record with three unsigned durations")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Path to the PANEL657 mining_cuda.cu")
    run(parser.parse_args().source)
