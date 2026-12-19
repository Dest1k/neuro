"""Measure late preparation on the CPU proof worker, without modifying production."""
import argparse
import json
from pathlib import Path
import re
import statistics
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proofwork_cpu"))
import team

ORDERS = (("base", "late"), ("late", "base")) * 2
SCHEMA = "neuro.proofcache_prewarm.v2"


def parse(output, ledger, mode, generation):
    # Reuse the fleet replay, proof check and HOLD #3 selected in PROOFTEAM1.
    record = team.parse(output, ledger, mode, generation)
    rows = [s.split() for s in output.splitlines() if s]
    call, = [r for r in rows if r[0] == "call"]
    renewal, = [r for r in rows if r[:2] == ["command", "4"]]
    stats, = [r for r in rows if r[0] == "stats"]
    start = record["start"]
    d = record["delay_ns"]
    d["entry"] = int(call[5]) - start
    d["lease_end"] = int(call[7]) - start
    d["renewal"] = int(renewal[2]) - start
    record["counts"] = dict(zip(("attempts", "tiles", "submits", "accepted", "fatal", "unknown"),
                                (int(stats[i]) for i in (2, 4, 5, 6, 8, 12)), strict=True))
    markers = [r for r in rows if r[0] == "prewarm"]
    if markers:
        marker, = markers
        assert marker[1] == call[3] == call[4] != call[2]
        d["prep_start"], d["prep_end"] = (int(s) - start for s in marker[2:])
    return record


def collect(build):
    binaries = {"base": build / "proofwork_probe", "late": build / "proofcache_prewarm"}
    samples = []
    with tempfile.TemporaryDirectory(prefix="proofcache-") as directory:
        root = Path(directory)
        for i, order in enumerate(ORDERS):
            template = root / f"template-{i}"
            subprocess.run([sys.executable, "-IBS", team.ISOLATE, binaries["base"], "init", template],
                           cwd=root, check=True, stdout=subprocess.DEVNULL, timeout=20)
            # A fresh template per block. The two arms use identical work by slot.
            for arm in order:
                group = team.series(binaries[arm], template, root, (1,) * 4, len(samples),
                                    aligned=False, parse_record=parse)
                samples.append(dict(arm=arm, **group))
    return dict(schema=SCHEMA, scenario=team.SCENARIO, hold=3, rayon_setting=2, samples=samples)


def spans(record, arm):
    assert record["mode"] == 1
    assert record["counts"] == dict(attempts=1, tiles=61440, submits=1, accepted=1,
                                    fatal=0, unknown=0)
    d = record["delay_ns"]
    assert d["entry"] <= d["lease_end"] <= 0 <= d["write_end"] <= d["flush"]
    assert d["lease_end"] <= d["build_start"] < d["build_end"]
    assert d["build_end"] <= d["verify_start"] < d["verdict"] <= d["ack"]
    assert 0 <= d["read_hold"] <= d["dropped"] <= d["ack"] <= d["flush"] <= d["renewal"]
    if arm == "late":
        assert d["lease_end"] <= d["prep_start"] < d["prep_end"] <= min(0, d["build_start"])
    else:
        assert "prep_start" not in d and "prep_end" not in d
    return dict(entry_to_verdict=d["verdict"] - d["entry"],
                entry_to_ack=d["ack"] - d["entry"], hold_to_ack=d["ack"])


def summarize(data):
    assert data["schema"] == SCHEMA and data["scenario"] == "natural_build" and data["hold"] == 3
    assert data["rayon_setting"] == 2 and len(data["samples"]) == 2 * len(ORDERS)
    deltas, prep = [], []
    early_read = early_drop = 0
    for i, order in enumerate(ORDERS):
        groups = data["samples"][2*i:2*i+2]
        assert tuple(g["arm"] for g in groups) == order
        arms = {g["arm"]: g["records"] for g in groups}
        for group in groups:
            records = group["records"]
            assert len(records) == 4
            assert min(r["hold_offset_ns"] for r in records) == 0
            start = max(r["hold_offset_ns"] + r["delay_ns"]["build_start"] for r in records)
            for k, end in (("build_overlap_ns", "build_end"), ("proof_overlap_ns", "verdict")):
                stop = min(r["hold_offset_ns"] + r["delay_ns"][end] for r in records)
                assert group[k] == max(0, stop - start)
            for record in records:
                d = record["delay_ns"]
                early_read += d["read_hold"] < d["verdict"]
                early_drop += d["dropped"] < d["verdict"]
        for base, late in zip(arms["base"], arms["late"], strict=True):
            assert re.fullmatch(r"[a-f0-9]{64}", base["proof_sha256"])
            assert base["proof_sha256"] == late["proof_sha256"]
            a, b = spans(base, "base"), spans(late, "late")
            deltas.append({k: b[k] - a[k] for k in a})
            d = late["delay_ns"]
            prep.append(d["prep_end"] - d["prep_start"])
    result = dict(pairs=len(deltas), read_before_verdict=early_read,
                  dropped_before_verdict=early_drop, prep_median_ns=statistics.median(prep))
    for k in deltas[0]:
        values = [p[k] for p in deltas]
        result[k] = dict(median_ns=statistics.median(values), faster=sum(x < 0 for x in values),
                         blocks_ns=[statistics.median(values[i:i+4]) for i in range(0, len(values), 4)])
    return result


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions for evidence validation")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--capture", type=Path, help="CPU build directory, new archive only")
    args = parser.parse_args()
    if args.capture:
        if args.archive.exists():
            parser.error("Use a fresh archive path")
        data = collect(args.capture.resolve())
        result = summarize(data)
        with args.archive.open("x", encoding="ascii") as stream:
            print(json.dumps(data, indent=2), file=stream)
    else:
        result = summarize(json.loads(args.archive.read_text()))
    print(json.dumps(result, indent=2))
