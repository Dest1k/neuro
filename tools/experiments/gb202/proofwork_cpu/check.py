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
    for case in ("early_build", "drop_early", "early_eof",
                 "panel_hold", "drop_panel", "panel_eof", "panel_fail_swap"):
        yield case, 0, 1
    yield "early_build", 1, 1


def validate(text, case, index, mode, generation):
    def rows(name):
        return [s.split() for s in text.splitlines() if s.startswith(name + " ")]

    (group,) = rows("group")
    assert group[1:5] == [case, str(index), str(mode), generation]
    if case == "early_build" and index:
        (first,) = rows("first")
        assert first[1:] == ["1", "1", "1", group[5], "2", "0", "1"]
    calls, events = rows("call"), rows("event")
    (times,) = rows("times")
    (stats,) = rows("stats")
    assert len(calls) == index + 1 + (case == "resume")
    assert int(stats[1]) == len(calls) == int(stats[13]) and int(stats[12]) == 0
    assert stats[2] == stats[3] == stats[5] == stats[6]
    assert int(stats[4]) == int(stats[6]) * int(group[5])
    assert all(e[2] == calls[0][2] for e in events)
    if case == "panel_fail_swap":
        assert mode == 1 and index == 0 and calls[0][3:5] == ["0", "0"]
        assert calls[0][8:] == ["0"] * 4 + ["-1", "0"]
    else:
        assert all((c[2] != c[3]) == (mode == 1) for c in calls)
    expected = ["NDRAIN2 1"]
    if case.startswith(("drop_", "reject")) or case in ("build_exception", "panel_fail_swap"):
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
            else "panel" if case == "panel_fail_swap" else "builder"
        )
    else:
        assert stats[8:10] == ["0", "0"]
        expected.append("NRESUME1 2")
        if case in ("eof", "held_eof", "early_eof", "panel_eof"):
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
    if case in {"panel_hold", "drop_panel", "panel_eof", "panel_fail_swap"}:
        read = int(times[6 if case == "panel_eof" else 5])
        entered, dropped, replaced, released = map(int, times[7:11])
        assert int(calls[0][7]) <= int(times[1]) <= int(times[3]) <= read <= entered <= released
        if case == "drop_panel":
            assert dropped == 0
        else:
            assert entered <= dropped <= released
        if case == "panel_fail_swap":
            assert dropped <= replaced <= released
        else:
            hit, = rows("hit")
            assert released <= int(hit[2]) <= int(calls[0][8])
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
        elif fields[0] == "trim_read":
            record["trim_read"] = relative(fields[1])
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


TRIM_CASES = ("trim_joint", "trim_split", "trim_build", "drop_trim", "reject_trim")


def verify_trim(record):
    case = record["case"]
    events, snapshots = replay(record)
    assert case in TRIM_CASES and len(record["calls"]) == 1
    _, _, lease, build, _, verify, verdict = record["calls"][0]
    read, _, entered, finished, opened, stop, joined = record["control"]
    initial, permit, warm, trim = record["commands"]
    assert [row[0] for row in record["commands"]] == [1, 2, 3, 4]
    assert [row[3] for row in record["commands"]] == [0, 1000, 0, 0]
    assert initial[2] <= permit[1] <= lease <= warm[1] <= read
    assert trim[1] <= record["trim_read"] <= entered <= opened
    assert opened <= (build if case == "trim_build" else verify) < verdict <= joined
    assert opened <= stop <= joined
    if case == "trim_joint":
        assert warm[1:3] == trim[1:3] and read == record["trim_read"]
    else:
        assert read <= trim[1]
    if case in ("drop_trim", "reject_trim"):
        assert not finished and not events and snapshots == {1: 0}
    else:
        assert entered <= finished <= opened
        assert list(events) == [2, 3, 4] and snapshots == {1: 0, 3: 128, 4: 128}
        assert (
            events[3][0] <= entered
            and verdict <= events[3][-1] <= events[4][0] <= events[4][-1]
        )
    assert record["accepted"] == (case != "reject_trim")


def save(path, records):
    if path:
        with path.open("x", encoding="ascii") as output:
            for record in records:
                print(json.dumps(record, separators=(",", ":")), file=output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument(
        "--trim", action="store_true", help="Run only the warm-to-trim controls"
    )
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

        template = root / "initial"
        run("probe", "init", template)
        reference = None
        records = []
        if args.trim:
            passed = [
                line for line in run("trim").splitlines() if line.startswith("PASS ")
            ]
            assert len(passed) == 50
            print(*passed, sep="\n")
            for seq, case in enumerate(TRIM_CASES, 101):
                ledger = root / str(seq)
                shutil.copyfile(template, ledger)
                generation = f"{seq:032x}"
                text = run("probe", "run", ledger, generation, case, "0", "1")
                stats, events = validate(text, case, 0, 1, generation)
                record = evidence(text, case, generation)
                record["accepted"] = int(stats[5])
                verify_trim(record)
                records.append(record)
                print(case, *stats, "|", ", ".join(events), flush=True)
            save(args.evidence, records)
            return
        print(run("boundaries").strip())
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
        save(args.evidence, records)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    main()
