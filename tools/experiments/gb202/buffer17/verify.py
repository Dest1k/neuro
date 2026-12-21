# SPDX-License-Identifier: MIT
"""Offline trace checks only. These cannot authorize or start a run."""
import argparse
import json
from pathlib import Path

ARMS = ("keep", "release")
MARKS = (
    "begin signal dispatch visible query refused drained ack cancel_start cancel_end "
    "settled sampled resume resumed claim_start claim_end reserve18_start reserve18_end "
    "reserve19_start reserve19_end scan_start prepare18_start prepare18_end prepare19_start "
    "prepare19_end scan_end first finish_start first_settled end"
).split()
COUNTS = "first_index reserved issued completed cancelled blocked".split()
ALLOCS = "device_allocs host_allocs device_alloc_ns host_alloc_ns upload_ns upload_bytes".split()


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


def held_memory(rows, *, pid, start_ns, end_ns, loaded, windows, finished, total_bytes):
    """Read the monitor's .ctx iterator once across both pauses and the gap."""
    observed = absent = False
    retained = {name: [] for name in ARMS}
    prev = 0
    for raw in rows:
        need(len(raw) < 4096 and raw.endswith(b"\n"), "context line")
        row = json.loads(raw)
        need(type(row) is list and len(row) == 3, "context record")
        lo, hi, cards = row
        need(prev < integer(lo) <= integer(hi), "context clock")
        prev = hi
        if lo < start_ns or hi > end_ns:
            continue
        need(type(cards) is list and len(cards) == 4 and cards[1:] == [None]*3,
             "unexpected context outside GPU0")
        if cards[0] is None:
            # Empty startup is possible until keep.begin. No wholly interior
            # empty sample is consistent with the two arms sharing a context.
            need(hi > finished or (not observed and lo < loaded), "early context loss")
            if observed and lo >= finished:
                absent = True
            continue
        need(not absent and type(cards[0]) is list and len(cards[0]) == 2,
             "context reappeared")
        owner, used = map(integer, cards[0])
        need(owner == pid and 0 < used <= total_bytes and used < 2**63, "unexpected worker")
        observed = True
        for name, (sampled, resume) in windows.items():
            if sampled <= lo and hi <= resume:
                retained[name].append(used)
    need(absent, "missing final context clearance")
    results = {}
    for name, values in retained.items():
        need(len(values) >= 2, "missing held context observations for " + name)
        results[name] = dict(count=len(values), min_bytes=min(values), max_bytes=max(values))
    return results


def intervals(t, row, release, model):
    # Acknowledgement can race the cancellation checkpoint. Both precede sampling.
    need(t["begin"] <= t["signal"] <= t["dispatch"] <= t["visible"] <= t["query"]
         <= t["refused"] <= t["drained"] <= t["ack"] <= t["sampled"], "invalid drain")
    need(t["visible"] - t["signal"] < 100_000_000, "late signal")
    need(t["drained"] <= t["cancel_start"] <= t["cancel_end"] <= t["settled"]
         <= t["sampled"] <= t["resume"] - 150_000_000, "invalid settlement or pause")
    need(t["resume"] <= t["resumed"] <= t["claim_start"] <= t["claim_end"]
         <= t["reserve18_start"] <= t["reserve18_end"] <= t["reserve19_start"]
         <= t["reserve19_end"] <= t["scan_start"] <= t["prepare18_start"]
         <= t["prepare18_end"] <= t["prepare19_start"] <= t["prepare19_end"]
         <= t["scan_end"] <= t["first"] <= t["finish_start"] <= t["first_settled"],
         "invalid recovery order")

    metrics = {k: integer(row[k]) for k in ALLOCS}
    need((metrics["device_allocs"], metrics["host_allocs"]) == ((7, 1) if release else (0, 0)),
         "allocation counts")
    for k in ("device_alloc_ns", "host_alloc_ns"):
        need((metrics[k] > 0) == (release and not model), "allocation duration")
    metrics["alloc_ns"] = metrics["device_alloc_ns"] + metrics["host_alloc_ns"]
    need(metrics["alloc_ns"] <= t["prepare19_start"] - t["prepare18_end"],
         "allocation exceeds gap between preparations")

    for k in ("visible", "refused", "drained", "ack", "settled"):
        metrics["signal_to_" + k + "_ns"] = t[k] - t["signal"]
    for k in ("cancel", "claim", "reserve18", "reserve19", "scan", "prepare18", "prepare19"):
        metrics[k + "_ns"] = t[k + "_end"] - t[k + "_start"]
    need((metrics["upload_ns"] == 0) == (metrics["upload_bytes"] == 0), "upload time and bytes")
    need(not model or not metrics["upload_bytes"], "model reported CUDA transfer")
    need(metrics["alloc_ns"] + metrics["upload_ns"] <= metrics["scan_ns"]
         - metrics["prepare18_ns"] - metrics["prepare19_ns"], "impossible memory time")
    metrics["held_ns"] = t["resume"] - t["sampled"]
    metrics["resume_ns"] = t["resumed"] - t["resume"]
    metrics["finish_ns"] = t["first_settled"] - t["finish_start"]
    metrics["first_ready_ns"] = t["first"] - t["resume"]
    metrics["first_accounted_ns"] = t["first_settled"] - t["resume"]
    # Partition first_ready_ns into disjoint costs. The inclusive scan
    # already contains both preparations and allocation. Finish follows first.
    metrics["claim_reserves_ns"] = metrics["claim_ns"] + metrics["reserve18_ns"] + metrics["reserve19_ns"]
    metrics["prepare_ns"] = metrics["prepare18_ns"] + metrics["prepare19_ns"]
    metrics["remaining_ns"] = (metrics["first_ready_ns"] - metrics["claim_reserves_ns"]
                               - metrics["prepare_ns"] - metrics["alloc_ns"] - metrics["upload_ns"])
    return metrics


def check(raw, *, pid, start_ns, end_ns, model=False, contexts=None):
    """The caller supplies the observed PID and enclosing CLOCK_MONOTONIC interval."""
    need(type(raw) is bytes and 0 < len(raw) <= 8192 and raw.endswith(b"\n")
         and raw.count(b"\n") == 1 and b"\r" not in raw, "expected one complete line")
    d = json.loads(raw, object_pairs_hook=record)
    fields(d, "schema backend pid width cut_index shape keep release".split())
    need(d["schema"] == "neuro.buffer17.v1" and
         d["backend"] == ("host-model" if model else "sm120"), "trace type")
    need(integer(d["pid"]) == integer(pid) > 0 and
         integer(d["width"]) == 2 and integer(d["cut_index"]) == 16, "process or layout")
    need(type(d["shape"]) is list and
         list(map(integer, d["shape"])) == [1536, 5120, 4096], "geometry")
    prev = integer(start_ns)
    identity = None
    windows = {}
    report = {"backend": d["backend"], "pid": pid}
    for name in ARMS:
        release = name == "release"
        row = d[name]
        fields(row, COUNTS + ALLOCS + ["pending", "samples"] + [k + "_ns" for k in MARKS])
        need([integer(row[k]) for k in COUNTS] == [18, 64, 63, 63, 1, 1], "consumed prefix")
        need(row["pending"] is True, "inconclusive stream state")
        t = {k: integer(row[k + "_ns"]) for k in MARKS}
        need(prev < t["begin"] < t["drained"] and t["resumed"] < t["first"]
             and t["first_settled"] < t["end"] <= integer(end_ns), "outside run or unordered")
        prev = t["end"]
        metrics = report[name] = intervals(t, row, release, model)
        windows[name] = t["sampled"], t["resume"]
        samples = row["samples"]
        need(type(samples) is list and len(samples) == 3, "memory samples")
        for i, sample in enumerate(samples):
            fields(sample, "context stream total_bytes free_bytes resident".split())
            ids = tuple(integer(sample[k]) for k in ("context", "stream", "total_bytes"))
            if identity is None:
                identity = ids
            need(ids == identity, "context/stream continuity")
            need(sample["resident"] is (not release or i != 1), "buffer residency")
            need(2048 << 20 <= integer(sample["free_bytes"]) <= ids[2], "free memory")
        free = [x["free_bytes"] for x in samples]
        if release:
            need(free[1] > free[0], "no visible release")
        metrics.update(free_bytes=free, free_delta_bytes=free[1] - free[0],
                       common_attempts=46, common_ns=t["end"] - t["resume"],
                       common_per_second=46e9 / (t["end"] - t["resume"]))
    if not model:
        need(contexts is not None, "missing independent observation")
        retained = held_memory(contexts, pid=pid, start_ns=start_ns, end_ns=end_ns,
                               loaded=d["keep"]["begin_ns"], windows=windows,
                               finished=d["release"]["end_ns"], total_bytes=identity[2])
        for name in ARMS:
            report[name]["retained"] = retained[name]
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
