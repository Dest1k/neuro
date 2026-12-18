"""Finite local checks for the integrated proof worker, without a network peer."""

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from fleet_drain import _record_bytes

CASES = (
    "slow_verify",
    "build_stall",
    "stale_build",
    "stale_verified",
    "build_exception",
    "reject",
    "reject_swap",
    "reject_eof",
    "reject_drop",
    "drop_exception",
    "drop_build",
    "drop_pending",
    "eof",
    "held_eof",
    "warm",
    "ttl",
    "queued",
    "stop",
    "resume",
    "unprofiled",
)


def schedule():
    yield "slow_verify", 0, 2  # Same binary, worker off.
    for case in CASES:
        yield case, int(case == "drop_pending"), 1
        if case in {
            "stale_build",
            "stale_verified",
            "build_exception",
            "reject",
            "reject_swap",
        }:
            yield case, 1, 1


def validate(text, case, index, mode, generation):
    def rows(name):
        return [s.split() for s in text.splitlines() if s.startswith(name + " ")]

    (group,) = rows("group")
    assert group[1:5] == [case, str(index), str(mode), generation]
    calls, events = rows("call"), rows("event")
    (times,) = rows("times")
    (stats,) = rows("stats")
    assert len(calls) == index + 1 + (case == "resume")
    assert int(stats[1]) == len(calls) == int(stats[13]) and int(stats[12]) == 0
    assert stats[2] == stats[3] == stats[5] == stats[6]
    assert int(stats[4]) == int(stats[6]) * int(group[5])
    assert all(e[2] == calls[0][2] for e in events)
    assert all((c[2] != c[3]) == (mode == 1) for c in calls)
    expected = ["NDRAIN2 1"]
    if case.startswith(("drop_", "reject")) or case == "build_exception":
        assert stats[8:10] == ["1", "1"]
        assert int(stats[6]) == index + case.startswith("drop_")
        if index:
            expected.append("NRESUME1 2")
        if case == "reject_eof":
            expected.append("NPIPE1 CLOSED")
        (failure,) = rows("failure")
        assert failure[1] == (
            "verification"
            if case.startswith("reject")
            else "reclaim"
            if case.startswith("drop_")
            else "builder"
        )
    else:
        assert stats[8:10] == ["0", "0"]
        expected.append("NRESUME1 2")
        if case in ("eof", "held_eof"):
            expected.append("NPIPE1 CLOSED")
        elif case == "ttl":
            expected.append("NDRAIN2 4")
        elif case == "resume":
            expected += ["NDRAIN2 3", "NRESUME1 4", "NDRAIN2 5"]
        elif case == "stop":
            expected.append("NDRAIN2 3")
        else:
            expected += ["NDRAIN2 3", "NDRAIN2 4"]
    actual = [" ".join(e[8:10]) for e in events]
    assert actual == expected, (actual, expected)
    for e in events:
        if e[8] != "NDRAIN2":
            continue
        assert e[16] == generation and e[15] == e[5]
        seen, admitted, submit, done, ack = map(int, e[10:15])
        assert admitted <= submit <= done <= seen <= ack <= int(e[1])
        if e[9] != "1":
            c = calls[-1 if e[9] == "5" else index]
            assert int(c[6]) <= done <= int(c[7])
            assert max(int(c[9]), int(c[11])) <= ack
    if mode == 1 and case in {"slow_verify", "build_stall", "stop"}:
        assert int(times[5]) <= int(times[8]) <= int(times[10]) <= int(calls[index][11])
    return stats[1:], actual


def replay(record):
    """Feed the actual command spans and worker lines to the fleet reader."""
    commands = {
        seq: (start, end, duty)
        for seq, start, end, duty in record["commands"]
        if seq > 1
    }
    wire = ("\n".join(record["events"]) + "\n").encode("ascii")
    return _record_bytes(
        wire, commands, shutdown_ns=record["closed"], generation=record["generation"]
    )


def evidence(text, case, generation):
    # Keep one relative clock per process. Omit the journal, thread IDs and proof bytes.
    lines = [line.split() for line in text.splitlines()]
    frames = [list(map(int, l[1:])) for l in lines if l[0] == "command"]
    origin = frames[0][1] - 1

    def relative(stamp):
        return int(stamp) - origin if int(stamp) else 0

    record = {
        "case": case,
        "generation": generation,
        "closed": None,
        "events": [],
        "calls": [],
        "commands": [
            [seq, relative(start), relative(end), rate]
            for seq, start, end, rate in frames
        ],
    }
    for fields in lines:
        if fields[0] == "closed":
            record["closed"] = relative(fields[1])
        elif fields[0] == "call":
            record["calls"].append([relative(t) for t in fields[5:12]])
        elif fields[0] == "times":
            record["control"] = [relative(fields[i]) for i in (5, 6, 7, 8, 10, 11, 12)]
        if fields[0] == "event":
            fields = fields[8:]
        width = {"NDRAIN2": 5, "NRESUME1": 3, "NPIPE1": 1}.get(fields[0])
        if width:
            fields[2 : 2 + width] = [str(relative(t)) for t in fields[2 : 2 + width]]
            record["events"].append(" ".join(fields))
    replay(record)
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument(
        "--evidence", type=Path, help="New file for anonymized relative clocks"
    )
    args = parser.parse_args()
    build = args.build.resolve()
    isolate = Path(__file__).resolve().parents[1] / "gapwire_cpu" / "isolate.py"
    prefix = [sys.executable, "-IBS", str(isolate)]
    with tempfile.TemporaryDirectory(prefix="proofwork-") as directory:
        root = Path(directory)
        (root / "tmp").mkdir()

        def run(tool, *parts):
            return subprocess.run(
                [*prefix, build / ("proofwork_" + tool), *parts],
                cwd=root,
                stdout=subprocess.PIPE,
                text=True,
                timeout=16,
                check=True,
            ).stdout

        print(run("boundaries").strip())
        template = root / "initial"
        run("probe", "init", template)
        reference = None
        records = []
        for seq, (case, index, mode) in enumerate(schedule(), 1):
            ledger = root / str(seq)
            shutil.copyfile(template, ledger)
            generation = f"{seq:032x}"
            output = run(
                "probe", "run", ledger, generation, case, str(index), str(mode)
            )
            stats, events = validate(output, case, index, mode, generation)
            records.append(evidence(output, case, generation))
            if case == "slow_verify":
                digest = hashlib.sha256(
                    Path(str(ledger) + ".0.proof").read_bytes()
                ).digest()
                if mode == 2:
                    reference = digest
                else:
                    assert digest == reference
            print(case, index, mode, *stats, "|", ", ".join(events), flush=True)
        for condition in ("continuous", "lapse"):
            ledger = root / condition
            shutil.copyfile(template, ledger)
            generation = f"{seq + 1:032x}"
            seq += 1
            text = run("expired", ledger, generation, condition)
            records.append(evidence(text, condition, generation))
            assert text.count("NRESUME1 3 ") == (condition == "lapse")
            print(condition, text.splitlines()[-1])
        assert (root / "continuous").read_bytes() == (root / "lapse").read_bytes()
        if args.evidence:
            with args.evidence.open("x", encoding="ascii") as output:
                for record in records:
                    print(json.dumps(record, separators=(",", ":")), file=output)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    main()
