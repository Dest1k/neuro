"""Inject HOLD while committing zero Bt. Compare isolated executions of the real CPU engine."""

import argparse
import csv
import runpy
import shutil
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

fixture = runpy.run_path(str(Path(__file__).with_name("prepresume.py")))


def execute(root, binary, *args):
    return subprocess.check_output(
        [sys.executable, "-IBS", fixture["ISOLATE"], binary, *args],
        cwd=root,
        text=True,
        timeout=20,
    )


def observe(lines, scenario, generation, index, order):
    def row(key):
        (value,) = fixture["rows"](lines, key)
        return tuple(map(int, value[1:]))

    first, last, chunks = row("commit")
    hold, end, rate = row("command 3")[1:]
    assert chunks == 320 and rate == 0 and first < last
    assert row("metrics")[0] <= first <= hold <= end
    _, _, _, read, _, drop, _, _, received, _, decision, admitted = row("metrics")
    (ack3,) = fixture["rows"](lines, "NDRAIN2 3")
    ack = int(ack3[6])
    if scenario == "commit_hold":
        # A stock synchronous issuer first reads HOLD at the final check.
        # Keep it asserted through cancellation on both sides of the comparison.
        assert fixture["rows"](lines, "group") == [["group", scenario, generation]]
        assert row("stats") == (0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1)
        owner, compute_owner, drop_owner, releases, calls = row("control")
        assert owner == drop_owner > 0 and releases == 1
        assert not (calls or compute_owner or admitted) and decision >= last
        events = [
            r.split()
            for r in lines.splitlines()
            if r.startswith(("NDRAIN", "NPIPE", "NRESUME"))
        ]
        assert [r[:2] for r in events] == [["NDRAIN2", "1"], ["NDRAIN2", "3"]]
        for event in events:
            assert len(event) == 9 and event[7:] == ["0", generation]
            assert event[3:6] == ["0"] * 3
        assert hold <= read <= int(ack3[2]) <= drop <= ack <= received
        record = {"next": 1, "cancelled": 1, "same_read": None, "releases": releases}
    else:
        case = "resume" if scenario == "commit_resume" else "resume_hold"
        record = fixture["parse"](lines, case, generation, order, index)
    return {
        "in_window": int(end <= last),
        "sent_ns": hold - first,
        "last_ns": last - first,
        "read_ns": read - hold,
        "drop_ns": drop - hold,
        "ack_ns": ack - hold,
        "receipt_ns": received - hold,
        "before_last": int(received < last),
        "decision_ns": decision - first,
        "next_index": record["next"],
        "cancelled": record["cancelled"],
        "same_read": record["same_read"],
        "releases": record["releases"],
    }


def report(data):
    for case in ("all", "commit_resume", "commit_stop"):
        if case != "all" and not any(r["scenario"] == case for r in data):
            continue
        subset = [r for r in data if case in ("all", r["scenario"])]
        pairs = [
            sorted(subset[i : i + 2], key=lambda r: r["variant"])
            for i in range(0, len(subset), 2)
        ]
        both = [(a, b) for a, b in pairs if int(a["in_window"]) and int(b["in_window"])]
        print(case, len(both), "of", len(pairs), "pairs in window")
        for field in ("read_ns", "drop_ns", "receipt_ns", "decision_ns"):
            left, right = zip(
                *[(int(a[field]), int(b[field])) for a, b in both], strict=True
            )
            print(
                field,
                *(statistics.median(c) / 1e6 for c in (left, right)),
                "paired delta",
                statistics.median(b - a for a, b in zip(left, right, strict=True))
                / 1e6,
                "faster",
                sum(b < a for a, b in zip(left, right, strict=True)),
            )
        for k in (0, 1):
            values = [int(t[k]["receipt_ns"]) for t in both]
            print(
                k,
                "before last",
                sum(int(t[k]["before_last"]) for t in both),
                "over 5ms",
                sum(v > 5000000 for v in values),
                "max ms",
                max(values) / 1e6,
            )


def main(control, candidate, output, hold=False):
    if not __debug__:
        raise RuntimeError("Enable assertions")
    records = []
    with (
        tempfile.TemporaryDirectory() as tmp,
        output.open("x", encoding="ascii", newline="") as stream,
    ):
        root = Path(tmp)
        template = root / "template"
        execute(root, control, "init", template)
        cases = ("commit_hold",) if hold else ("commit_resume", "commit_stop")
        for i in range(64 // len(cases)):
            for j, case in enumerate(cases):
                order = (i + j) % 2
                generation = f"{len(cases) * i + j + 1:032x}"
                for v in (order, 1 - order):
                    work = root / f"{i}-{j}-{v}"
                    work.mkdir()
                    ledger = work / "job"
                    shutil.copyfile(template, ledger)
                    result = execute(
                        work, (control, candidate)[v], "run", ledger, generation, case
                    )
                    row = dict(
                        scenario=case,
                        pair=i,
                        order=order,
                        variant=v,
                        **observe(result, case, generation, i, order),
                    )
                    if not records:
                        writer = csv.DictWriter(
                            stream, fieldnames=row, lineterminator="\n"
                        )
                        writer.writeheader()
                    writer.writerow(row)
                    stream.flush()
                    records.append(row)
    report(records)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--hold", action="store_true", help="keep HOLD through final admission"
    )
    for name in ("control", "candidate", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    main(
        args.control.resolve(),
        args.candidate.resolve(),
        args.output.resolve(),
        args.hold,
    )
