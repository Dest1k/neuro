"""Mirrored CPU runs. Only compare delays relative to each process's own HOLD."""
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

ISOLATE = HERE.parent / "gapwire_cpu" / "isolate.py"
SCENARIO = "natural_build"
ORDERS = ((0, 1, 1, 0), (1, 0, 0, 1))
METRICS = ("read_hold", "dropped", "verdict", "ack", "flush")


def parse(output, ledger, mode, generation, *, scenario=SCENARIO):
    stats, _ = check.validate(output, scenario, 0, mode, generation)
    check.evidence(output, scenario, generation)  # includes the fleet reader
    lines = [line.split() for line in output.splitlines() if line]

    def one(name, index=0, tag=None):
        row, = (r for r in lines if r[0] == name and (tag is None or r[index] == tag))
        return row

    # Command 3 requests the trim. Command 4 only renews it after acceptance.
    _, _, start, end, rate = one("command", 1, "3")
    event = one("event", 9, "3")
    assert rate == "0" and event[8] == "NDRAIN2" and event[16] == generation
    assert int(event[15]) == int(stats[3]) == 61440
    assert int(stats[1]) == int(stats[2]) == int(stats[4]) == int(stats[5]) == 1
    assert int(stats[7]) == int(stats[11]) == 0
    call = one("call")
    proof = Path(str(ledger) + ".0.proof").read_bytes()
    assert int(call[12]) == 0 and len(proof) == int(call[13]) > 0
    times = one("times")
    start = int(start)
    read, entered, dropped = (int(times[i]) for i in (5, 7, 8))
    begin, built, verify, verdict = map(int, call[8:12])
    seen, ack, flush = (int(event[i]) for i in (10, 14, 1))
    assert 0 < start <= int(end) <= int(times[4])
    assert start <= read <= seen <= entered <= dropped <= ack <= flush
    assert 0 < begin < built <= verify < verdict <= ack
    # Keep late reads in the sample, including when W misses the proof window.
    stamps = dict(write_end=int(end), build_start=begin, build_end=built,
                  verify_start=verify, verdict=verdict, read_hold=read,
                  dropped=dropped, ack=ack, flush=flush)
    return dict(mode=mode, start=start, proof_sha256=hashlib.sha256(proof).hexdigest(),
                delay_ns={k: t - start for k, t in stamps.items()})


def series(binary, template, root, modes, index, aligned, *, parse_record=parse):
    processes = []
    try:
        for slot, mode in enumerate(modes):
            work = root / f"series-{index}-slot-{slot}"
            work.mkdir()
            ledger = work / "job"
            shutil.copyfile(template, ledger)
            generation = f"{index * 4 + slot + 1:032x}"
            cmd = [sys.executable, "-IBS", ISOLATE, binary, "run", ledger,
                   generation, SCENARIO, "0", str(mode), "--team-start" if aligned else "--rayon-two"]
            proc = subprocess.Popen(cmd, cwd=work, stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, text=True)
            processes.append((proc, ledger, mode, generation))
        if aligned:
            # Each child has its own alarm. No waiting after the HOLD path starts.
            for proc, *_ in processes:
                assert proc.stdout.readline() == "rayon 2\n"
                assert proc.stdout.readline() == "ready\n"
            for proc, *_ in processes:
                proc.stdin.write("G")
                proc.stdin.flush()
        records = []
        for proc, ledger, mode, generation in processes:
            output, _ = proc.communicate(timeout=20)
            if proc.returncode:
                raise subprocess.CalledProcessError(proc.returncode, proc.args)
            if not aligned:
                assert output.startswith("rayon 2\n")
            records.append(parse_record(output, ledger, mode, generation))
    finally:
        for proc, *_ in processes:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            proc.stdin.close()
            proc.stdout.close()

    # Only the processes in one series share an overlap window.
    origin = min(r["start"] for r in records)
    for r in records:
        r["hold_offset_ns"] = r.pop("start") - origin

    def times(key):
        return [r["hold_offset_ns"] + r["delay_ns"][key] for r in records]

    last_start = max(times("build_start"))
    return dict(records=records,
                build_overlap_ns=max(0, min(times("build_end")) - last_start),
                proof_overlap_ns=max(0, min(times("verdict")) - last_start))


def compare(groups):
    paired = []
    for a, b in zip(*(g["records"] for g in groups), strict=True):
        base, worker = (a, b) if a["mode"] == 0 else (b, a)
        assert base["mode"] == 0 and worker["mode"] == 1
        assert base["proof_sha256"] == worker["proof_sha256"]
        paired.append({k: worker["delay_ns"][k] - base["delay_ns"][k] for k in METRICS})
    assert len(paired) == 4
    return dict(schema="neuro.proofwork_team.v2", scenario=SCENARIO, rayon_setting=2,
                series=groups, worker_minus_base_ns=paired,
                median_worker_minus_base_ns={
                    k: statistics.median(p[k] for p in paired) for k in METRICS})


def collect(build, aligned):
    if not __debug__:
        raise RuntimeError("Enable assertions for evidence validation")
    binary = (build / "proofwork_probe").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="proofteam-") as directory:
        root = Path(directory)
        template = root / "initial"
        subprocess.run([sys.executable, "-IBS", ISOLATE, binary, "init", template],
                       cwd=root, check=True, stdout=subprocess.DEVNULL, timeout=20)
        result = compare([series(binary, template, root, modes, i, aligned)
                          for i, modes in enumerate(ORDERS)])
        return dict(result, aligned=aligned)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--align", action="store_true",
                        help="Release all builders together before their HOLD triggers")
    args = parser.parse_args()
    text = json.dumps(collect(args.build, args.align), indent=2)
    if args.output:
        with args.output.open("x", encoding="ascii") as stream:
            print(text, file=stream)
    print(text)
