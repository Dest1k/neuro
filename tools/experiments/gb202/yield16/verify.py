# SPDX-License-Identifier: MIT
"""Offline trace checks only. These cannot authorize or start a run."""
import argparse
import json
from pathlib import Path

MARKS = "begin signal dispatch visible query refused drained ack settled sampled resume resumed first first_settled end".split()
CUT = "signal dispatch visible query refused ack".split()
COUNTS = "first_index reserved issued completed cancelled blocked".split()


def need(ok, what):
    if not ok:
        raise ValueError(what)


def integer(n):
    need(type(n) is int and 0 <= n < 2**64, "expected uint64")
    return n


def record(pairs):
    obj = dict(pairs)
    need(len(pairs) == len(obj), "duplicate key")
    return obj


def fields(obj, names):
    need(type(obj) is dict and obj.keys() == set(names), "fields")


def held_memory(rows, *, pid, start_ns, end_ns, loaded, sampled, resume, finished):
    """Use the monitor's .ctx records for the whole enclosing child interval."""
    observed = absent = False
    retained = []
    prev = 0
    for raw in rows:
        need(len(raw) < 4096 and raw.endswith(b"\n"), "context line")
        lo, hi, cards = json.loads(raw)
        need(prev < integer(lo) <= integer(hi), "context clock")
        prev = hi
        if lo < start_ns or hi > end_ns:
            continue
        need(type(cards) is list and len(cards) == 4 and cards[1:] == [None]*3,
             "unexpected context outside GPU0")
        if cards[0] is None:
            # The first snapshot precedes continuous.begin_ns. Even if NVML
            # has yet to see this PID, a wholly interior empty sample conflicts
            # with the worker's account. No extra sample is required.
            need(hi > finished or (not observed and lo < loaded), "early context loss")
            if observed and lo >= finished:
                absent = True
            continue
        need(not absent and type(cards[0]) is list and len(cards[0]) == 2,
             "context reappeared")
        owner, used = map(integer, cards[0])
        need(owner == pid and 0 < used < 2**63, "unexpected worker")
        observed = True
        if sampled <= lo and hi <= resume:
            retained.append(used)
    need(absent and len(retained) >= 2, "missing held or cleared context observations")
    return {"count": len(retained), "min_bytes": min(retained), "max_bytes": max(retained)}


def check(raw, *, pid, start_ns, end_ns, model=False, contexts=None):
    """The caller supplies the observed PID and enclosing CLOCK_MONOTONIC interval."""
    need(type(raw) is bytes and 0 < len(raw) <= 8192 and raw.endswith(b"\n")
         and raw.count(b"\n") == 1 and b"\r" not in raw, "expected one complete line")
    d = json.loads(raw, object_pairs_hook=record)
    fields(d, "schema backend pid width cut_index shape continuous yield".split())
    need(d["schema"] == "neuro.yield16.v1" and
         d["backend"] == ("host-model" if model else "sm120"), "trace type")
    need(integer(d["pid"]) == integer(pid) > 0 and
         integer(d["width"]) == 2 and integer(d["cut_index"]) == 16, "process or layout")
    need(type(d["shape"]) is list and
         list(map(integer, d["shape"])) == [1536, 5120, 4096], "geometry")
    prev = integer(start_ns)
    identity = None
    report = {"backend": d["backend"], "pid": pid}
    for cut, name in enumerate(("continuous", "yield")):
        row = d[name]
        fields(row, COUNTS + ["pending", "samples"] + [k + "_ns" for k in MARKS])
        need([integer(row[k]) for k in COUNTS] == [18, 64, 64-cut, 64-cut, cut, cut],
             "consumed prefix")
        need(row["pending"] is bool(cut), "inconclusive stream state")
        t = {k: integer(row[k + "_ns"]) for k in MARKS}
        need(prev < t["begin"] < t["drained"] <= t["settled"] <= t["sampled"] <= t["resume"]
             <= t["resumed"] < t["first"] <= t["first_settled"] < t["end"]
             <= integer(end_ns), "outside run or unordered")
        prev = t["end"]
        if cut:
            need(t["begin"] <= t["signal"] <= t["dispatch"] <= t["visible"]
                 <= t["query"] <= t["refused"] <= t["drained"] <= t["ack"]
                 <= t["sampled"] <= t["resume"] - 150_000_000, "invalid drain")
            need(t["visible"] - t["signal"] < 100_000_000, "late signal")
        else:
            need(not any(t[k] for k in CUT), "revoked control")
        samples = row["samples"]
        need(type(samples) is list and len(samples) == 3, "memory samples")
        for i, sample in enumerate(samples):
            fields(sample, "context stream total_bytes free_bytes resident".split())
            ids = tuple(integer(sample[k]) for k in ("context", "stream", "total_bytes"))
            if identity is None:
                identity = ids
            need(ids == identity, "context/stream continuity")
            need(sample["resident"] is (not cut or i != 1), "buffer residency")
            need(2048 << 20 <= integer(sample["free_bytes"]) <= ids[2], "free memory")
        free = [x["free_bytes"] for x in samples]
        if cut:
            need(free[1] > free[0], "no visible release")
        metrics = report[name] = {
            "free_bytes": free, "first_ready_ns": t["first"] - t["resume"],
            "first_accounted_ns": t["first_settled"] - t["resume"],
            "common_attempts": 46, "common_ns": t["end"] - t["resume"],
            "common_per_second": 46e9 / (t["end"] - t["resume"]),
        }
        if cut:
            for k in ("visible", "refused", "drained", "ack", "settled"):
                metrics["signal_to_" + k + "_ns"] = t[k] - t["signal"]
            metrics["free_delta_bytes"] = free[1] - free[0]
            metrics["held_ns"] = t["resume"] - t["sampled"]
            if not model:
                need(contexts is not None, "missing independent observation")
                metrics["retained"] = held_memory(
                    contexts, pid=pid, start_ns=start_ns, end_ns=end_ns,
                    loaded=d["continuous"]["begin_ns"], sampled=t["sampled"],
                    resume=t["resume"], finished=t["end"])
                need(metrics["retained"]["max_bytes"] <= identity[2], "impossible allocation")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path)
    parser.add_argument("--contexts", type=Path, required=True)
    parser.add_argument("--pid", type=int, required=True)
    parser.add_argument("--start-ns", type=int, required=True)
    parser.add_argument("--end-ns", type=int, required=True)
    args = parser.parse_args()
    with args.trace.open("rb") as stream, args.contexts.open("rb") as contexts:
        result = check(stream.read(8193), pid=args.pid, start_ns=args.start_ns,
                       end_ns=args.end_ns, contexts=contexts)
    print(json.dumps(result, sort_keys=True))
