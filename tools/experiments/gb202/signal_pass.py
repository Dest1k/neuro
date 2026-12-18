"""SIGNALPASS1 matched CPU measurements. Default to the archived timing data."""

import argparse
import json
import subprocess
from hashlib import sha256
from pathlib import Path
from statistics import median
from time import monotonic_ns

if __package__:
    from .capture_proof_cost import STREAM, parse
    from .proof_cost import p95, require
else:
    from capture_proof_cost import STREAM, parse
    from proof_cost import p95, require


DATA = Path(__file__).resolve().parents[3] / "docs" / "gb202-signal-pass-20261218.jsonl"
DIGEST = "9f3d296527ae98a1e2c08e386a3983c47589e41b0f177ea0cdf44597e8b42f70"
ORDERS = ("AB", "BA", "BA", "AB")
PLAN = {"main": ORDERS * 2, "aux": ORDERS}
TARGETS = {
    ("main", "A"): "neuro_compact_proof_times",
    ("main", "B"): "sp_times_probe",
    ("aux", "A"): "sp_times_aux_A",
    ("aux", "B"): "sp_times_aux_B",
}


def schedule():
    for series, orders in PLAN.items():
        for pair, order in enumerate(orders, 1):
            for variant in order:
                yield series, pair, variant


def decode(series, stream, stderr, begin, end):
    """Emit only durations and offsets within one build. Verify all 40 proofs."""
    require(sha256(stream).hexdigest() == STREAM)
    lines = stderr.splitlines(keepends=True)
    require(series in PLAN and len(lines) == (122 if series == "aux" else 82))
    bounds = parse(b"".join(lines[:82]), "bounds", begin)
    calls = []
    previous = begin
    for k, (build, verify, offset) in enumerate(bounds):
        start = begin + offset
        require(previous <= start and build > 0 and verify > 0)
        previous = start + build + verify
        require(previous <= end)
        call = [build, verify]
        if series == "aux":
            label, a, b = lines[82 + k].split()
            require(label == b"signals" and start <= int(a) < int(b) <= start + build)
            call.extend([int(a) - start, int(b) - start])
        calls.append(call)
    return calls


def capture(build_dir):
    for series, pair, variant in schedule():
        target = build_dir.resolve() / TARGETS[series, variant]
        begin = monotonic_ns()
        process = subprocess.run(
            [str(target)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            env={"LC_ALL": "C", "RAYON_NUM_THREADS": "2", "CUDA_VISIBLE_DEVICES": ""},
            timeout=30,
            check=True,
        )
        calls = decode(series, process.stdout, process.stderr, begin, monotonic_ns())
        yield {"series": series, "pair": pair, "variant": variant, "calls": calls}


def durations(series, call):
    require(len(call) == (4 if series == "aux" else 2))
    require(all(type(x) is int for x in call))
    b, v = call[:2]
    require(b > 0 and v > 0)
    result = {"build": b, "verify": v, "total": b + v}
    if series == "aux":
        start, end = call[2:]
        require(0 <= start < end <= b)
        result.update(signals=end - start, other_build=b - (end - start))
    return result


def distribution(values):
    return {
        "n": len(values),
        "min": min(values),
        "p50": median(values),
        "p95": p95(values),
        "max": max(values),
        "sum": sum(values),
        "over_5ms": sum(v > 5_000_000 for v in values),
    }


def change(a, b):
    return 100 * (b - a) / a


def compare(pairs, orders):
    """Match positions first. Each pair of processes has one vote."""
    results = []
    all_a, all_b = [], []
    for (a, b), order in zip(pairs, orders, strict=True):
        all_a.extend(a)
        all_b.extend(b)
        results.append(
            {
                "order": order,
                "delta_ns": median(y - x for x, y in zip(a, b, strict=True)),
                "pct": median(change(x, y) for x, y in zip(a, b, strict=True)),
                "wins": sum(y < x for x, y in zip(a, b, strict=True)),
                "p95_lower": p95(b) < p95(a),
            }
        )
    effects = [item["pct"] for item in results]
    omitted = [median(effects[:i] + effects[i + 1 :]) for i in range(len(effects))]
    return {
        "A": distribution(all_a),
        "B": distribution(all_b),
        "pairs": results,
        "paired_ns": median(item["delta_ns"] for item in results),
        "paired_pct": median(effects),
        "min_pct": min(effects),
        "max_pct": max(effects),
        "faster_pairs": sum(x < 0 for x in effects),
        "faster_k": sum(item["wins"] for item in results),
        "lower_p95_pairs": sum(item["p95_lower"] for item in results),
        "by_order_pct": {
            order: median(r["pct"] for r in results if r["order"] == order)
            for order in ("AB", "BA")
        },
        "omit_one_pct": [min(omitted), max(omitted)],
        "sum_pct": change(sum(all_a), sum(all_b)),
        "p95_pct": change(p95(all_a), p95(all_b)),
    }


def summarize(rows):
    runs = {}
    for key, row in zip(schedule(), rows, strict=True):
        require(key == (row["series"], row["pair"], row["variant"]))
        require(type(row["pair"]) is int and len(row["calls"]) == 40)
        runs[key] = [durations(key[0], call) for call in row["calls"]]
    report = {}
    for series, orders in PLAN.items():
        report[series] = {}
        for phase, indices in [("first", range(1)), ("warm", range(1, 40))]:
            fields = {}
            for field in runs[series, 1, "A"][0]:
                pairs = [
                    [[runs[series, p, v][k][field] for k in indices] for v in "AB"]
                    for p in range(1, len(orders) + 1)
                ]
                fields[field] = compare(pairs, orders)
            report[series][phase] = fields
    return report


def archived():
    raw = DATA.read_bytes()
    require(sha256(raw).hexdigest() == DIGEST)
    return [json.loads(line) for line in raw.splitlines()]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--capture", nargs=2, type=Path, metavar=("BUILD_DIR", "NEW_JSONL")
    )
    args = parser.parse_args()
    if args.capture:
        build, output = args.capture
        with output.open("x") as f:
            rows = list(capture(build))
            report = summarize(rows)
            for row in rows:
                print(json.dumps(row, separators=(",", ":")), file=f)
    else:
        report = summarize(archived())
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
