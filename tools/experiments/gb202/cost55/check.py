# SPDX-License-Identifier: MIT
"""Exercise BCEXIT7 C/H dispatch in one CPU fixture and check pair arithmetic."""
import csv
import hashlib
import io
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile

BASE = "c5f35f78398722d74835479b75bac818553f6c62"
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT / "tools/experiments/gb202/ct_mirror12"))
import ct_mirror as mirror

checks = 0


def require(ok, label):
    global checks
    checks += 1
    if not ok:
        raise RuntimeError(label)


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def prepare(work):
    names = [
        "native/include/neuro/attempt_profile.hpp",
        "native/include/neuro/mining_cuda.hpp",
        "native/include/neuro/fullk.hpp",
        "native/host/neuro_miner.cpp",
        "native/cuda/mining_cuda.cu",
    ]
    for name in names:
        dest = work / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(git("show", BASE + ":" + name))
    miner = (work / "native/host/neuro_miner.cpp").read_text()
    require("if (timing && profile.sample)" in miner, "BCEXIT7 timing branch")
    require("timing ? &profile.issue : nullptr" in miner, "BCEXIT7 host-only branch")
    cuda = (work / "native/cuda/mining_cuda.cu").read_text()
    require("class SampleEvents" in cuda and "SampleEvents* events = nullptr" in cuda,
            "BCEXIT7 optional CUDA events")
    snippet = subprocess.check_output([
        "sed", "-n", "/^ *using neuro::host::TranscriptDownload;$/,/^ *timing ? &profile.issue : nullptr);$/p",
        str(work / "native/host/neuro_miner.cpp"),
    ])
    require(snippet.count(b"timing ? &profile.issue : nullptr") == 1, "compute_one extraction")
    (work / "compute_one.inc").write_bytes(snippet)
    patch = HERE.parent / "hostmarks47/hostmarks47.patch"
    with patch.open("rb") as source:
        subprocess.run(["patch", "--batch", "--forward", "--fuzz=0", "-s", "-d", str(work),
                        "-p1"], stdin=source, check=True)
    header = (work / "native/include/neuro/attempt_profile.hpp").read_text()
    require("static constexpr bool host_only = NEURO_HOSTMARKS47 == 1;" in header,
            "host-only compile-time switch")
    require("sample = !host_only && attempts >= warmup" in header, "host-only sample guard")
    (work / "candidate").mkdir()
    (work / "candidate/mode.cpp").write_bytes((HERE / "mode.cpp").read_bytes())
    (work / "hostmarks47").mkdir()
    fixture = (HERE.parent / "hostmarks47/check.cpp").read_text()
    anchor = '              << " sample branches, " << actual.size() << " groups\\n";\n}'
    require(fixture.count(anchor) == 1, "fixture return anchor")
    (work / "hostmarks47/check.cpp").write_text(
        fixture.replace(anchor, anchor[:-2] + '\n    return 0;\n}'))


def compile_candidate(work, tag):
    binary = work / (tag + ".bin")
    optimization = ["-O2"]
    if os.environ.get("COST55_SANITIZE") == "1":
        optimization = ["-O1", "-g", "-fsanitize=address,undefined", "-fno-omit-frame-pointer",
                        "-fno-sanitize-recover=all", "-no-pie"]
    subprocess.run([
        "g++", "-std=c++17", *optimization, "-Wall", "-Wextra", "-Werror",
        "-DNEURO_HOSTMARKS47=1", "-I", str(work), "-I", str(work / "native/include"),
        str(work / "candidate/mode.cpp"), "-o", str(binary),
    ], cwd=work, check=True)
    return binary


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def expected_digest():
    value = 14695981039346656037
    for attempt in range(384):
        value ^= attempt
        value = value * 1099511628211 % (1 << 64)
    return value


def run_raw(binary, mode):
    env = os.environ.copy()
    env["CUDA_VISIBLE_DEVICES"] = ""
    return subprocess.run([str(binary), mode], cwd=binary.parent, env=env,
                          text=True, capture_output=True, timeout=15)


def validate_c(result):
    require(result.returncode == 0, "C execution: " + result.stderr)
    require("NSTEP2" not in result.stdout and "NHOSTMARKS47" not in result.stdout,
            "C emitted a profile")
    require(result.stdout == f"COST55 C attempts=384 rollovers=6 digest={expected_digest()}\n",
            "C changed work or counters")


def validate_h(result):
    require(result.returncode == 0, "H execution: " + result.stderr)
    require(result.stdout.startswith("NHOSTMARKS47 1\n"), "missing H marker")
    require(len([line for line in result.stdout.splitlines() if line.startswith("NSTEP2 ")]) == 2,
            "H group count")
    require("384 attempts, 128 accounted, 127 gaps, 0 sample branches, 2 groups" in result.stderr,
            "H changed attempts, gaps or samples")


def run_mode(binary, mode, build):
    before = sha(binary)
    result = run_raw(binary, mode)
    require(sha(binary) == before == build, "binary changed within or between runs")
    if mode == "C":
        validate_c(result)
    else:
        validate_h(result)


def csv_pair(order, c_us, h_us, build):
    rows = [mirror.NEW_HEADER]
    for mode in order:
        us = c_us if mode == "C" else h_us
        for window in mirror.INTERVALS:
            attempts = 60000 if window == "job" else int(3_800_000 / us)
            seconds = attempts * us / 1_000_000
            start = "" if window == "job" else "2"
            end = "" if window == "job" else repr(2 + seconds)
            samples = "" if window == "job" else "80"
            rows.append([
                mode, window, attempts, repr(seconds), start, end, samples,
                mirror.MAC, attempts * 61440, repr(attempts * mirror.MAC / 1e12 / seconds),
                repr(seconds * 1e6 / attempts), build,
            ])
    dst = io.StringIO(newline="")
    csv.writer(dst).writerows(rows)
    return dst.getvalue().encode()


def check_order101(build):
    # H occupies T's slot only for arithmetic. D_CH = 12 and D_HC = 8.
    ct_raw = csv_pair("CT", 100, 112, build)
    tc_raw = csv_pair("TC", 111, 119, build)
    ct, ct_build = mirror.read_new_pair(ct_raw, "CT")
    tc, tc_build = mirror.read_new_pair(tc_raw, "TC")
    require(ct_build == tc_build == build, "ORDER101 build identity")
    contrasts = list(mirror.compare_new(ct, ct_build, tc, tc_build))
    require(len(contrasts) == 2, "ORDER101 interval count")
    for _, _, center, position in contrasts:
        require(math.isclose(center, 10, abs_tol=1e-5), "ORDER101 mode contrast")
        require(math.isclose(position, 2, abs_tol=1e-5), "ORDER101 position contrast")
    try:
        mirror.read_new_pair(ct_raw, "TC")
        raise RuntimeError("reversed ORDER101 rows accepted")
    except ValueError:
        checks_plus()
    try:
        list(mirror.compare_new(ct, ct_build, tc, "different-build"))
        raise RuntimeError("ORDER101 build mismatch accepted")
    except ValueError:
        checks_plus()


def checks_plus():
    global checks
    checks += 1


def check_breakages(work):
    header = work / "native/include/neuro/attempt_profile.hpp"
    original = header.read_text()
    key = "sample = !host_only && attempts >= warmup"
    require(header.read_text().count(key) == 1, "mutation anchor")
    header.write_text(original.replace(key, "sample = attempts >= warmup"))
    events = compile_candidate(work, "broken-events")
    result = run_raw(events, "H")
    fixture = (work / "hostmarks47/check.cpp").read_text().splitlines()
    line = fixture.index("        require(profile.sample == sampled && observed.sampled == sampled);") + 1
    require(result.returncode == 1 and result.stderr.strip() == f"hostmarks47 check line {line}",
            "expected the H sample guard failure")
    header.write_text(original)

    mode = work / "candidate/mode.cpp"
    original_mode = mode.read_text()
    require(original_mode.count("digest ^= sequence;") == 1, "digest mutation anchor")
    mode.write_text(original_mode.replace("digest ^= sequence;", "digest ^= sequence + 1;"))
    broken = compile_candidate(work, "broken-digest")
    try:
        validate_c(run_raw(broken, "C"))
        raise RuntimeError("changed C work accepted")
    except RuntimeError as exc:
        require("changed work or counters" in str(exc), "unexpected digest failure")
    mode.write_text(original_mode)


def main():
    require(BASE == "c5f35f78398722d74835479b75bac818553f6c62", "frozen baseline")
    (ROOT / "build").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="cost55.", dir=ROOT / "build") as tmp:
        work = Path(tmp)
        prepare(work)
        binary = compile_candidate(work, "candidate")
        build = sha(binary)
        for order in (("C", "H"), ("H", "C")):
            for mode in order:
                run_mode(binary, mode, build)
        check_order101(build)
        check_breakages(work)
    print(f"PASS {checks} COST55 checks, one binary {build}, C/H in both orders; CPU only")


if __name__ == "__main__":
    main()
