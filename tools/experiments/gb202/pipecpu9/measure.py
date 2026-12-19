"""Measure one inner attempt with and without nested timing, in reversed orders."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile


MODES = ("base", "lease", "quiet", "periodic")
ISOLATE = Path(__file__).resolve().parents[1] / "gapwire_cpu" / "isolate.py"


def validate_counts(row, mode):
    gated = mode in ("quiet", "periodic")
    frames = 64 if mode == "periodic" else 1
    expected = dict(attempts=4096, series=64, last_index=63, drops=0, commands=frames,
                    control_calls=0 if mode == "base" else 4096,
                    read_zero=4096 if gated else 0, read_actual=frames if gated else 0)
    if mode not in MODES or row["variant"] != mode:
        raise ValueError("unexpected mode")
    for key, value in expected.items():
        if type(row[key]) is not int or row[key] != value:
            raise ValueError(f"{mode}: unexpected {key}")
    if not 0 <= row["control_ns"] <= row["total_ns"] or row["total_ns"] <= 0:
        raise ValueError("invalid nested timing")


def validate(row, mode, timed):
    validate_counts(row, mode)
    tags = [" ".join(line.split()[:2]) for line in row.pop("events").splitlines()]
    expected = ["NDRAIN2 1"]
    if mode in ("quiet", "periodic"):
        expected.append("NRESUME1 2" if mode == "quiet" else "NRESUME1 3")
    if tags != expected:
        raise ValueError(f"{mode}: inconsistent startup events {tags}")
    row["startup_events"] = tags
    for field in ("control_ns", "median_control_ns", "p95_control_ns"):
        if (row[field] > 0) != (timed and mode != "base") or row[field] < 0:
            raise ValueError(f"{mode}: unexpected {field}")
        if not timed:
            row[field] = None
    return row


def run(binary, mode, work, timed):
    cmd = [sys.executable, "-IBS", ISOLATE, binary, mode]
    if not timed:
        cmd.append("--outer-only")
    output = subprocess.run(cmd, cwd=work, stdout=subprocess.PIPE, text=True,
                            timeout=130, check=True).stdout
    return validate(json.loads(output), mode, timed)


def collect(binary):
    binary = binary.resolve(strict=True)
    records = []
    # Each mode sees both orders of the timer comparison. The base has no callback.
    plan = [(m, timed) for m in MODES for timed in (True, False)]
    with tempfile.TemporaryDirectory(prefix="pipecpu9-") as directory:
        for order, modes in enumerate((plan, reversed(plan))):
            for mode, timed in modes:
                work = Path(directory) / f"{order}-{mode}-{timed}"
                work.mkdir()
                record = run(binary, mode, work, timed)
                records.append(dict(record, order=order, nested_timing=timed))
    # Keep quantiles with their original run. Two medians cannot be pooled.
    return {
        "schema": "neuro.pipecpu9.v2",
        "series_per_run": 64,
        "attempts_per_series": 64,
        "warmup_series": 2,
        "runs": records,
        "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    text = json.dumps(collect(args.binary), indent=2)
    if args.output:
        with args.output.open("x", encoding="ascii") as stream:
            print(text, file=stream)
    print(text)
