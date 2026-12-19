"""Compare stock and early-service W after ComputeLease, relative to HOLD 3."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import team


SCENARIO = "early_build"
ORDERS = ((0, 1, 1, 0), (1, 0, 0, 1))
METRICS = ("read_hold", "read_after_lease", "dropped", "reclaim_after_lease",
           "verdict", "ack", "flush")


def series(baseline, candidate, template, root, variants, index):
    processes = []
    try:
        for slot, variant in enumerate(variants):
            work = root / f"series-{index}-slot-{slot}"
            work.mkdir()
            ledger = work / "job"
            shutil.copyfile(template, ledger)
            generation = f"{index * 4 + slot + 1:032x}"
            binary = baseline if variant == 0 else candidate
            proc = subprocess.Popen(
                [sys.executable, "-IBS", team.ISOLATE, binary, "run", ledger,
                 generation, SCENARIO, "0", "1", "--rayon-two"],
                cwd=work, stdout=subprocess.PIPE, text=True,
            )
            processes.append((proc, ledger, variant, generation))
        records = []
        for proc, ledger, variant, generation in processes:
            output, _ = proc.communicate(timeout=20)
            if proc.returncode:
                raise subprocess.CalledProcessError(proc.returncode, proc.args, output)
            assert output.startswith("rayon 2\n")
            record = team.parse(output, ledger, 1, generation, scenario=SCENARIO)
            hit, = (line.split() for line in output.splitlines() if line.startswith("hit "))
            record["generation"] = generation
            call, = (line.split() for line in output.splitlines() if line.startswith("call "))
            record["variant"] = variant
            record["delay_ns"]["lease"] = int(call[7]) - record["start"]
            record["delay_ns"]["read_after_lease"] = (
                record["delay_ns"]["read_hold"] - record["delay_ns"]["lease"])
            record["delay_ns"]["reclaim_after_lease"] = (
                record["delay_ns"]["dropped"] - record["delay_ns"]["lease"])
            record["pre_library_ns"] = int(call[8]) - int(call[7])
            assert record["delay_ns"]["lease"] <= 0 <= record["delay_ns"]["read_hold"]
            # A late read is a result, not a reason to discard a process.
            # The post-panel checkpoint is earlier than the builder FFI.
            delays = record["delay_ns"]
            delays["before_proof"] = int(hit[2]) - record["start"]
            assert delays["lease"] <= delays["before_proof"] <= delays["build_start"]
            record["reclaimed_by_checkpoint"] = delays["dropped"] <= delays["before_proof"]
            records.append(record)
    finally:
        for proc, *_ in processes:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            proc.stdout.close()

    origin = min(record["start"] for record in records)
    for record in records:
        record["hold_offset_ns"] = record.pop("start") - origin
    return {"records": records,
            "hold_write_spread_ns": max(r["hold_offset_ns"] for r in records)}


def compare(groups):
    pairs = []
    for slot, (a, b) in enumerate(zip(*(g["records"] for g in groups), strict=True)):
        assert a["variant"] != b["variant"]
        baseline, candidate = (a, b) if a["variant"] == 0 else (b, a)
        assert baseline["proof_sha256"] == candidate["proof_sha256"]
        pair = {"slot": slot, "proof_sha256": baseline["proof_sha256"]}
        for metric in METRICS:
            pair[metric + "_delta_ns"] = (
                candidate["delay_ns"][metric] - baseline["delay_ns"][metric])
        pairs.append(pair)
    assert len(pairs) == 4
    records = [record for group in groups for record in group["records"]]
    return {
        "schema": "neuro.proofearly.v1",
        "scenario": SCENARIO,
        "rayon_setting": 2,
        "series": groups,
        "pairs": pairs,
        "median_delay_ns": {
            name: {metric: statistics.median(
                record["delay_ns"][metric] for record in records
                if record["variant"] == variant) for metric in METRICS}
            for name, variant in (("baseline", 0), ("candidate", 1))
        },
        "median_candidate_minus_baseline_ns": {
            metric: statistics.median(pair[metric + "_delta_ns"] for pair in pairs)
            for metric in METRICS
        },
    }


def collect(baseline, candidate):
    if not __debug__:
        raise RuntimeError("Enable assertions for evidence validation")
    baseline = baseline.resolve(strict=True)
    candidate = candidate.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="proofearly-") as directory:
        root = Path(directory)
        template = root / "initial"
        subprocess.run([sys.executable, "-IBS", team.ISOLATE, baseline, "init", template],
                       cwd=root, check=True, stdout=subprocess.DEVNULL, timeout=20)
        groups = [series(baseline, candidate, template, root, variants, index)
                  for index, variants in enumerate(ORDERS)]
        result = compare(groups)
        result["binary_sha256"] = {
            name: hashlib.sha256(path.read_bytes()).hexdigest()
            for name, path in (("baseline", baseline), ("candidate", candidate))
        }
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    text = json.dumps(collect(args.baseline, args.candidate), indent=2)
    if args.output:
        with args.output.open("x", encoding="ascii") as stream:
            print(text, file=stream)
    print(text)
