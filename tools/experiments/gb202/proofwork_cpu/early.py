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
import check
import team


SCENARIO = "early_build"
ORDERS = ((0, 1, 1, 0), (1, 0, 0, 1))
METRICS = ("read_hold", "read_after_lease", "dropped", "reclaim_after_lease",
           "before_proof", "build_start", "build_end", "verify_start", "verdict",
           "ack", "flush", "write_end")


def parse_second(output, ledger, generation):
    stats, _ = check.validate(output, SCENARIO, 1, 1, generation)
    check.evidence(output, SCENARIO, generation)
    lines = [line.split() for line in output.splitlines() if line]

    def one(name, index=0, tag=None):
        row, = (r for r in lines if r[0] == name and (tag is None or r[index] == tag))
        return row

    command = one("command", 1, "3")
    grant = one("command", 1, "2")
    event = one("event", 9, "3")
    assert command[4] == "0" and event[8] == "NDRAIN2" and event[16] == generation
    assert list(map(int, stats[:6])) == [2, 2, 2, 122880, 2, 2]
    assert int(event[15]) == int(stats[3]) and int(stats[12]) == 2
    assert int(stats[7]) == int(stats[11]) == 0
    calls = [r for r in lines if r[0] == "call"]
    hits = [r for r in lines if r[0] == "hit"]
    assert len(calls) == len(hits) == 2
    assert len({r[2] for r in calls}) == len({r[3] for r in calls}) == 1
    assert len({r[4] for r in calls}) == 1
    assert all(r[2] != r[3] and r[3] == r[4] for r in calls)
    proofs = []
    for index, call in enumerate(calls):
        proof = Path(str(ledger) + f".{index}.proof").read_bytes()
        assert int(call[12]) == 0 and len(proof) == int(call[13]) > 0
        proofs.append(hashlib.sha256(proof).hexdigest())
    assert proofs[0] != proofs[1]
    first = list(map(int, one("first")[1:]))
    assert first == [1, 1, 1, 61440, 2, 0, 1]
    times = one("times")
    start, end = int(command[2]), int(command[3])
    call = calls[1]
    read, entered, dropped = (int(times[i]) for i in (5, 7, 8))
    begin, built, verify, verdict = map(int, call[8:12])
    seen, ack, flush = (int(event[i]) for i in (10, 14, 1))
    assert 0 < start <= end <= int(times[4])
    flush_return = int(one("flush_return", 1, "3")[2])
    renewal = one("command", 1, "4")
    assert start <= read <= seen <= ack <= flush <= flush_return <= int(renewal[2])
    assert int(call[7]) <= entered <= dropped <= ack
    expired_reclaim = dropped < read
    if expired_reclaim:
        # The grant frame is stamped before write() in whole milliseconds.
        # Keep a conservative lower bound for attributing a pre-read release.
        assert dropped - int(grant[2]) >= 350_000_000
    else:
        assert read <= entered
    assert 0 < begin < built <= verify < verdict <= ack
    stamps = dict(write_end=end, build_start=begin, build_end=built,
                  verify_start=verify, verdict=verdict, read_hold=read,
                  dropped=dropped, ack=ack, flush=flush, flush_return=flush_return)
    # Grant durations have a different origin from all of the stamps above.
    grant_start = int(grant[2])
    assert 0 < grant_start <= int(calls[0][5]) < start
    delays = {k: t - start for k, t in stamps.items()}
    delays.update(grant_to_hold=start - grant_start, grant_to_ack=ack - grant_start)
    assert delays["grant_to_hold"] + delays["ack"] == delays["grant_to_ack"] > 0
    assert delays["grant_to_hold"] + delays["dropped"] == dropped - grant_start
    return dict(mode=1, start=start, proof_sha256=proofs[1], first_proof_sha256=proofs[0],
                same_worker=True, first_pool_accepted=True, first_control_ack_pending=True,
                expired_reclaim=expired_reclaim, reclaim_before_hold=dropped < start,
                grant_age_at_reclaim_ns=dropped - int(grant[2]),
                delay_ns=delays)


def series(baseline, candidate, template, root, variants, index, attempt_index):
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
                 generation, SCENARIO, str(attempt_index), "1", "--rayon-two"],
                cwd=work, stdout=subprocess.PIPE, text=True,
            )
            processes.append((proc, ledger, variant, generation))
        records = []
        for proc, ledger, variant, generation in processes:
            output, _ = proc.communicate(timeout=20)
            if proc.returncode:
                raise subprocess.CalledProcessError(proc.returncode, proc.args, output)
            assert output.startswith("rayon 2\n")
            if attempt_index:
                record = parse_second(output, ledger, generation)
            else:
                record = team.parse(output, ledger, 1, generation, scenario=SCENARIO)
            hits = [line.split() for line in output.splitlines() if line.startswith("hit ")]
            calls = [line.split() for line in output.splitlines() if line.startswith("call ")]
            hit, call = hits[attempt_index], calls[attempt_index]
            record["generation"] = generation
            record["attempt_index"] = attempt_index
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


def compare(groups, attempt_index):
    metrics = METRICS + (("flush_return", "grant_to_hold", "grant_to_ack") if attempt_index else ())
    pairs = []
    for slot, (a, b) in enumerate(zip(*(g["records"] for g in groups), strict=True)):
        assert a["variant"] != b["variant"]
        baseline, candidate = (a, b) if a["variant"] == 0 else (b, a)
        assert baseline["proof_sha256"] == candidate["proof_sha256"]
        if attempt_index:
            assert baseline["first_proof_sha256"] == candidate["first_proof_sha256"]
            assert baseline["same_worker"] and candidate["same_worker"]
            assert baseline["first_pool_accepted"] and candidate["first_pool_accepted"]
            assert baseline["first_control_ack_pending"] and candidate["first_control_ack_pending"]
        pair = {"slot": slot, "proof_sha256": baseline["proof_sha256"]}
        for metric in metrics:
            pair[metric + "_delta_ns"] = (
                candidate["delay_ns"][metric] - baseline["delay_ns"][metric])
        pairs.append(pair)
    assert len(pairs) == 4
    records = [record for group in groups for record in group["records"]]
    return {
        "schema": "neuro.proofhot.v2" if attempt_index else "neuro.proofearly.v1",
        "scenario": SCENARIO,
        "attempt_index": attempt_index,
        "rayon_setting": 2,
        "series": groups,
        "pairs": pairs,
        "median_delay_ns": {
            name: {metric: statistics.median(
                record["delay_ns"][metric] for record in records
                if record["variant"] == variant) for metric in metrics}
            for name, variant in (("baseline", 0), ("candidate", 1))
        },
        "median_candidate_minus_baseline_ns": {
            metric: statistics.median(pair[metric + "_delta_ns"] for pair in pairs)
            for metric in metrics
        },
    }


def collect(baseline, candidate, attempt_index):
    if not __debug__:
        raise RuntimeError("Enable assertions for evidence validation")
    baseline = baseline.resolve(strict=True)
    candidate = candidate.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="proofearly-") as directory:
        root = Path(directory)
        template = root / "initial"
        subprocess.run([sys.executable, "-IBS", team.ISOLATE, baseline, "init", template],
                       cwd=root, check=True, stdout=subprocess.DEVNULL, timeout=20)
        groups = [series(baseline, candidate, template, root, variants, index, attempt_index)
                  for index, variants in enumerate(ORDERS)]
        result = compare(groups, attempt_index)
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
    parser.add_argument("--index", type=int, choices=(0, 1), default=0)
    args = parser.parse_args()
    text = json.dumps(collect(args.baseline, args.candidate, args.index), indent=2)
    if args.output:
        with args.output.open("x", encoding="ascii") as stream:
            print(text, file=stream)
    print(text)
