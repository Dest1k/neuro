# SPDX-License-Identifier: MIT
"""Decompose a closed WIDE118 restart on the publisher's perf_counter clock."""
import hashlib
import json
from pathlib import Path
import sys

RANKS = ("0", "1", "2", "3")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def measure(report, resume):
    """Use only the first positive frame after the delivered group."""
    require(report["finished"] is True, "unfinished report")
    phases = report["phases"]
    require([p["name"] for p in phases] ==
            ["cold", "warmup", "warm_hold", "resume", "final"], "wrong phases")
    hold, active = phases[2:4]
    frames, index = report["frames"], active["frame"]
    require(type(index) is int and 0 < index < len(frames) and
            0 <= hold["frame"] < index < phases[4]["frame"] < len(frames), "frame index")
    prior, frame = frames[index-1:index+1]
    require(all(row["duty"] == [0]*4 for row in frames[hold["frame"]:index])
            and frame["duty"] == [1000]*4, "expected HOLD to resume")
    writes = frame["writes"]
    for rows in (writes, prior["sequences"], frame["sequences"], active["workers"],
                 resume["proof"], resume["handoff_ns"]):
        require(set(rows) == set(RANKS), "incomplete group")
    require(report["handoff_ns"] == resume["handoff_ns"], "wrong handoff")
    release = hold["request_end_ns"]
    begin, end = report["fresh_begin_ns"], report["fresh_end_ns"]
    start, finish = frame["start_ns"], frame["end_ns"]
    marks = [release, begin, end, start]
    for key in RANKS:
        worker, proof = active["workers"][key], resume["proof"][key]
        seq = frame["sequences"][key]
        require(type(seq) is int and seq == prior["sequences"][key] + 1 and
                seq == worker["sequence"] == proof["sequence"], "wrong grant sequence")
        # Work can continue between the resume proof and the final report.
        for field in ("previous_done_ns", "first_admitted_ns", "first_done_ns"):
            require(worker[field] == proof[field], "wrong worker evidence")
        lo, hi = writes[key]
        marks.extend((lo, hi))
    marks.append(finish)
    require(all(type(t) is int and t > 0 for t in marks)
            and marks == sorted(marks) and finish == marks[-2], "publication order")
    require(all(row["settled_to_grant"] == start-release
                for row in resume["handoff_ns"].values()), "wrong grant time")
    first = writes["0"][0]
    return dict(release_to_fresh_ns=begin-release, fresh_ns=end-begin,
                fresh_end_to_publish_ns=start-end, publish_to_write_ns=first-start,
                write_group_ns=finish-first, fresh_to_last_write_ns=finish-begin,
                margin_180_ns=180_000_000-(finish-begin),
                margin_200_ns=200_000_000-(finish-begin))


def closed(folder):
    raw = (folder/"worker-preserved/result.json").read_bytes()
    stop = json.loads((folder/"preserved/wstop.json").read_bytes())
    require(stop["group_empty"] is True and hashlib.sha256(raw).hexdigest() == stop["sha256"],
            "unverified report")
    resume = json.loads((folder/"preserved/wresume.json").read_bytes())
    return measure(json.loads(raw), resume)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: resume_timing.py DIRECTORY_WITH_CLOSED_B26_TO_B29")
    base = Path(sys.argv[1])
    print(json.dumps({f"B{i}": closed(base/f"b{i}") for i in range(26, 30)}, indent=2))
