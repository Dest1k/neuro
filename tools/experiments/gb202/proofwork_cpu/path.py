"""Decompose the first-to-second attempt transition in sequential W runs."""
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
import early
import team


ISOLATE = team.ISOLATE
SCENARIO = early.SCENARIO
ORDERS = ((0, 1), (1, 0))
METRICS = (
    "first_prepare", "first_compute", "first_done_to_lease", "first_pre_library",
    "first_build", "first_build_to_verify", "first_verify", "first_after_lease",
    "verdict_to_after_verify", "first_accounting", "first_ledger", "first_post_ledger",
    "transition", "after_verify_to_second_compute", "verdict_to_second_compute",
    "grant_to_second_compute", "second_compute", "second_done_to_hold",
    "grant_to_hold", "hold_to_ack", "grant_to_ack",
)


def parse(output, ledger, generation, variant, order, pair):
    assert output.startswith("rayon 2\n")
    record = early.parse_second(output, ledger, generation)
    lines = [line.split() for line in output.splitlines() if line]
    grant, = (r for r in lines if r[:2] == ["command", "2"])
    calls = [r for r in lines if r[0] == "call"]
    assert [r[1] for r in calls] == ["0", "1"]
    first, _ = (r for r in lines if r[0] == "hit")
    grant_start = int(grant[2])
    enter, done, lease, build, built, verify, verdict = map(int, calls[0][5:12])
    next_enter, next_done, next_lease = map(int, calls[1][5:8])
    after_verify, ledger_begin, ledger_end, finish = map(int, first[4:8])
    assert (grant_start <= enter < done <= lease <= build < built <= verify < verdict
            <= after_verify <= ledger_begin <= ledger_end <= finish <= next_enter
            < next_done <= next_lease <= record["start"])
    delays = record["delay_ns"]
    metrics = {
        "first_prepare": enter - grant_start,
        "first_compute": done - enter,
        "first_done_to_lease": lease - done,
        "first_pre_library": build - lease,
        "first_build": built - build,
        "first_build_to_verify": verify - built,
        "first_verify": verdict - verify,
        "first_after_lease": verdict - lease,
        "verdict_to_after_verify": after_verify - verdict,
        "first_accounting": finish - after_verify,
        "first_ledger": ledger_end - ledger_begin,
        "first_post_ledger": finish - ledger_end,
        "transition": next_enter - finish,
        "after_verify_to_second_compute": next_enter - after_verify,
        "verdict_to_second_compute": next_enter - verdict,
        "grant_to_second_compute": next_enter - grant_start,
        "second_compute": next_done - next_enter,
        "second_done_to_hold": record["start"] - next_done,
        "grant_to_hold": delays["grant_to_hold"],
        "hold_to_ack": delays["ack"],
        "grant_to_ack": delays["grant_to_ack"],
    }
    # Reconcile the complete path on the same clock before pairing processes.
    assert sum(metrics[name] for name in (
        "first_prepare", "first_compute", "first_done_to_lease", "first_pre_library",
        "first_build", "first_build_to_verify", "first_verify", "verdict_to_after_verify",
        "first_accounting", "transition", "second_compute", "second_done_to_hold",
        "hold_to_ack",
    )) == metrics["grant_to_ack"]
    return {"variant": variant, "order": order, "pair": pair,
            "generation": generation, "same_worker": record["same_worker"],
            "first_proof_sha256": record["first_proof_sha256"],
            "second_proof_sha256": record["proof_sha256"],
            "expired_reclaim": record["expired_reclaim"], "metrics_ns": metrics}


def collect(baseline, candidate):
    if not __debug__:
        raise RuntimeError("Enable assertions for evidence validation")
    baseline = baseline.resolve(strict=True)
    candidate = candidate.resolve(strict=True)
    records, pairs = [], []
    with tempfile.TemporaryDirectory(prefix="proofpath-") as directory:
        root = Path(directory)
        template = root / "initial"
        subprocess.run([sys.executable, "-IBS", ISOLATE, baseline, "init", template],
                       cwd=root, check=True, stdout=subprocess.DEVNULL, timeout=20)
        # Cross both orders on the same generation in separate workspaces.
        # Alternate the leading order so that neither gets a whole block first.
        for pair in range(4):
            for order in (pair % 2, 1 - pair % 2):
                variants = ORDERS[order]
                generation = f"{pair + 1:032x}"
                matched = []
                for variant in variants:
                    work = root / f"order-{order}-pair-{pair}-variant-{variant}"
                    work.mkdir()
                    ledger = work / "job"
                    shutil.copyfile(template, ledger)
                    binary = baseline if variant == 0 else candidate
                    output = subprocess.run(
                        [sys.executable, "-IBS", ISOLATE, binary, "run", ledger,
                         generation, SCENARIO, "1", "1", "--rayon-two"],
                        cwd=work, stdout=subprocess.PIPE, text=True,
                        timeout=20, check=True,
                    ).stdout
                    record = parse(output, ledger, generation, variant, order, pair)
                    records.append(record)
                    matched.append(record)
                baseline_record, integrated_record = sorted(matched, key=lambda x: x["variant"])
                for key in ("first_proof_sha256", "second_proof_sha256"):
                    assert baseline_record[key] == integrated_record[key]
                delta = {metric: integrated_record["metrics_ns"][metric]
                         - baseline_record["metrics_ns"][metric] for metric in METRICS}
                pairs.append({"order": order, "pair": pair, "metrics_ns": delta})

            for key in ("first_proof_sha256", "second_proof_sha256"):
                assert len({r[key] for r in records[-4:]}) == 1

    result = {
        "schema": "neuro.proofpath.v2",
        "scenario": SCENARIO,
        "attempt_index": 1,
        "processes": len(records),
        "verified_attempts": len(records) * 2,
        "max_processes_at_once": 1,
        "orders": [["baseline", "integrated"], ["integrated", "baseline"]],
        "records": records,
        "pairs": pairs,
        "median_metrics_ns": {
            name: {metric: statistics.median(
                record["metrics_ns"][metric] for record in records
                if record["variant"] == variant) for metric in METRICS}
            for name, variant in (("baseline", 0), ("integrated", 1))
        },
        "median_integrated_minus_baseline_ns": {
            metric: statistics.median(pair["metrics_ns"][metric] for pair in pairs)
            for metric in METRICS
        },
        "integrated_faster": {
            metric: sum(pair["metrics_ns"][metric] < 0 for pair in pairs)
            for metric in METRICS
        },
        "median_by_order_ns": {},
        "order1_minus_order0_ns": {},
        "binary_sha256": {
            name: hashlib.sha256(path.read_bytes()).hexdigest()
            for name, path in (("baseline", baseline), ("integrated", candidate))
        },
    }
    for name, variant in (("baseline", 0), ("integrated", 1)):
        result["median_by_order_ns"][name] = {
            str(order): {metric: statistics.median(
                record["metrics_ns"][metric] for record in records
                if record["variant"] == variant and record["order"] == order)
                for metric in METRICS}
            for order in (0, 1)
        }
        result["order1_minus_order0_ns"][name] = {
            metric: statistics.median(
                next(record for record in records if record["variant"] == variant
                     and record["order"] == 1 and record["pair"] == pair)["metrics_ns"][metric]
                - next(record for record in records if record["variant"] == variant
                       and record["order"] == 0 and record["pair"] == pair)["metrics_ns"][metric]
                for pair in range(4))
            for metric in METRICS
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
