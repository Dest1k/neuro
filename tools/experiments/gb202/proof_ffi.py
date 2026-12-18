"""Offline PROOFFFI1 replay. Only --capture runs the two local CPU fixtures."""

import argparse
import json
import subprocess
from hashlib import sha256
from itertools import pairwise
from pathlib import Path
from statistics import median
from time import monotonic_ns

if __package__:
    from .capture_proof_cost import STREAM, parse
    from .proof_cost import p95, require
else:
    from capture_proof_cost import STREAM, parse
    from proof_cost import p95, require


DATA = Path(__file__).resolve().parents[3] / "docs" / "gb202-proof-ffi-20261218.jsonl"
DIGEST = "66c727cfdfb442233584c00721edead8d35ea01d519b6cd721567dab708c401b"
ORDERS = ("AB", "BA", "BA", "AB") * 2
MARKS = [
    "signals",
    "commitments",
    "seeds",
    "tile",
    "output",
    "build_error",
    "b_in",
    "b_out",
    "string",
    "b_pre",
    "decoded",
    "b_return",
    "verify",
    "v_pre",
    "decoded",
    "verify_error",
    "v_in",
    "v_out",
]
STAGES = [
    "b_entry",
    "signal_rows",
    "signal_commitments",
    "signal_seeds",
    "tile",
    "output_buffer",
    "b_error_buffer",
    "ffi_build",
    "build_status",
    "find_and_copy",
    "b_decode",
    "b_structure",
    "b_return",
    "v_entry",
    "header_target",
    "v_decode",
    "v_structure",
    "v_error_buffer",
    "ffi_verify",
    "verify_status",
]


def schedule():
    for pair, order in enumerate(ORDERS, 1):
        for variant in order:
            yield pair, variant


def split(call):
    """Durations in ns. Only the 20 adjacent differences are additive."""
    require(len(call) == 20 and all(type(t) is int for t in call))
    b, v, *marks = call
    points = [0, *marks[:12], b, *marks[12:], b + v]
    require(all(x <= y for x, y in pairwise(points)))
    ns = {key: y - x for key, (x, y) in zip(STAGES, pairwise(points), strict=True)}
    require(0 < ns["ffi_build"] < b and 0 < ns["ffi_verify"] < v)
    require(sum(ns.values()) == b + v)
    ns.update(
        build=b,
        verify=v,
        total=b + v,
        signals=marks[3] - marks[0],
        b_preflight=marks[11] - marks[9],
        v_preflight=marks[15] - marks[13],
        result=b - marks[7],
        cpp_build=b - ns["ffi_build"],
        cpp_verify=v - ns["ffi_verify"],
    )
    ns["ffi"] = ns["ffi_build"] + ns["ffi_verify"]
    ns["cpp"] = ns["cpp_build"] + ns["cpp_verify"]
    ns["preflights"] = ns["b_preflight"] + ns["v_preflight"]
    return ns


def decode(pair, variant, stream, stderr, begin, end):
    """Check original output, then retain only durations and relative stamps."""
    require(sha256(stream).hexdigest() == STREAM)
    require(variant in ("A", "B"))
    lines = stderr.splitlines(keepends=True)
    require(len(lines) == (82 if variant == "A" else 1522))
    bounds = parse(b"".join(lines[:82]), "bounds", begin)
    calls = []
    previous = begin
    for i, (b, v, offset) in enumerate(bounds):
        start = begin + offset
        require(b > 0 and v > 0 and previous <= start and start + b + v <= end)
        previous = start + b + v
        call = [b, v]
        if variant == "B":
            for j, label in enumerate(MARKS):
                tag, name, t = lines[82 + i * 18 + j].split()
                require(tag == b"mark" and name.decode("ascii") == label)
                call.append(int(t) - start)
            split(call)
        calls.append(call)
    calibration = []
    for line in lines[802:]:
        tag, t = line.split()
        require(tag == b"cal" and previous <= int(t) <= end)
        previous = int(t)
        calibration.append(previous)
    return {
        "pair": pair,
        "variant": variant,
        "calls": calls,
        "cal_ns": [b - a for a, b in pairwise(calibration)],
    }


def capture(build):
    cache = (build / "CMakeCache.txt").read_text().splitlines()
    for flag in (
        "NEURO_COMPACT_WITNESS:BOOL=OFF",
        "NEURO_ENABLE_CUDA:BOOL=OFF",
        "NEURO_ENABLE_PROOF:BOOL=ON",
        "CMAKE_BUILD_TYPE:STRING=Release",
    ):
        require(flag in cache)
    binaries = {
        "A": build / "neuro_compact_proof_times",
        "B": build / "neuro_compact_proof_ffi",
    }
    require(all(p.is_file() for p in binaries.values()))
    for pair, variant in schedule():
        begin = monotonic_ns()
        process = subprocess.run(
            [binaries[variant]],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            env={"LC_ALL": "C", "RAYON_NUM_THREADS": "2", "CUDA_VISIBLE_DEVICES": ""},
            timeout=30,
            check=True,
        )
        yield decode(
            pair, variant, process.stdout, process.stderr, begin, monotonic_ns()
        )


def stats(values):
    return {
        "n": len(values),
        "min": min(values),
        "p50": median(values),
        "p95": p95(values),
        "max": max(values),
    }


def summarize(rows):
    runs = {}
    cal = []
    for (pair, v), row in zip(schedule(), rows, strict=True):
        require((pair, v) == (row["pair"], row["variant"]) and len(row["calls"]) == 40)
        require(len(row["cal_ns"]) == (719 if v == "B" else 0))
        require(all(type(t) is int and t >= 0 for t in row["cal_ns"]))
        cal.extend(row["cal_ns"])
        runs[pair, v] = []
        for call in row["calls"]:
            if v == "B":
                runs[pair, v].append(split(call))
            else:
                require(len(call) == 2 and all(type(t) is int and t > 0 for t in call))
                runs[pair, v].append(
                    {"build": call[0], "verify": call[1], "total": sum(call)}
                )

    def samples(v, indices):
        return [runs[pair, v][i] for pair in range(1, len(ORDERS) + 1) for i in indices]

    report = {"calibration_ns": stats(cal)}
    for phase, indices in (("first", range(1)), ("warm", range(1, 40))):
        probe = samples("B", indices)
        base = samples("A", indices)
        keys = ("build", "verify", "total")
        deltas = {
            key: [
                median(
                    runs[pair, "B"][i][key] - runs[pair, "A"][i][key] for i in indices
                )
                for pair in range(1, len(ORDERS) + 1)
            ]
            for key in keys
        }
        shares = {}
        for num, den in (
            ("ffi", "total"),
            ("signals", "build"),
            ("signal_commitments", "signals"),
            ("ffi_build", "build"),
            ("ffi_verify", "verify"),
            ("preflights", "total"),
        ):
            shares[num + "_of_" + den] = (
                100 * sum(r[num] for r in probe) / sum(r[den] for r in probe)
            )
        report[phase] = {
            "probe_ns": {key: stats([r[key] for r in probe]) for key in probe[0]},
            "control_ns": {key: stats([r[key] for r in base]) for key in keys},
            "share_pct": shares,
            "paired_median_delta_ns": deltas,
            "over_5_ms": {
                key: sum(r[key] > 5_000_000 for r in probe)
                for key in (*keys, "ffi_build", "ffi_verify", "ffi")
            },
            "both_within_5ms_but_sum_over": sum(
                max(r["build"], r["verify"]) <= 5_000_000 < r["total"] for r in probe
            ),
            "ffi_verify_in_slow_verify_ns": [
                r["ffi_verify"] for r in probe if r["verify"] > 5_000_000
            ],
        }
    return report


def replay():
    raw = DATA.read_bytes()
    require(sha256(raw).hexdigest() == DIGEST)
    return summarize(map(json.loads, raw.splitlines()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", type=Path, nargs=2, metavar=("BUILD", "NEW_JSONL"))
    args = parser.parse_args()
    if args.capture:
        build, out = args.capture
        with out.open("x") as f:
            rows = list(capture(build))
            result = summarize(rows)
            for row in rows:
                print(json.dumps(row, separators=(",", ":")), file=f)
    else:
        result = replay()
    print(json.dumps(result, indent=2, allow_nan=False))
