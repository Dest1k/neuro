# SPDX-License-Identifier: MIT
"""Reduce one BURST137 pair offline, after the operator verifies the journals."""
import argparse
import json
from pathlib import Path
import runpy

base = runpy.run_path(str(Path(__file__).resolve().parents[1] / "buffer17/verify.py"))
need, integer, fields = (base[k] for k in ("need", "integer", "fields"))
HASHES = 32 * 61_440 * 128 * 4096


def check(raw, *, widths, pid, start_ns, end_ns, contexts=None, model=False):
    need(type(raw) is bytes and 0 < len(raw) <= 8192 and raw.endswith(b"\n")
         and raw.count(b"\n") == 1 and b"\r" not in raw, "expected one trace")
    obj = json.loads(raw, object_pairs_hook=base["record"])
    fields(obj, "schema backend pid cut_index shape first second".split())
    need(obj["schema"] == "neuro.burst137.v1" and
         obj["backend"] == ("host-model" if model else "sm120"), "wrong backend")
    need(integer(obj["pid"]) == integer(pid) > 0 and integer(obj["cut_index"]) == 16
         and type(obj["shape"]) is list and list(map(integer, obj["shape"])) ==
         [1536, 5120, 4096], "unexpected job")
    need(len(widths) == 2 and all(integer(w) in (1, 2, 4, 8, 16) for w in widths)
         and widths.count(1) == 1, "expected reference and candidate")

    previous = integer(start_ns)
    windows, report = {}, {"backend": obj["backend"]}
    identity = None
    # The existing context reader uses two slot labels. Both retain memory.
    for slot, name, width in zip(base["ARMS"], ("first", "second"), widths):
        row = obj[name]
        fields(row, base["COUNTS"] + base["ALLOCS"] + [k + "_ns" for k in base["MARKS"]]
               + "pending samples width timed_batches timed_completed timed_begin_ns "
                 "timed_end_ns timed_ns scan_wall_ns".split())
        need(row["pending"] is True and [integer(row[k]) for k in base["COUNTS"]]
             == [18, 64, 63, 63, 1, 1], "cancel at 17 and resume at 18")
        t = {k: integer(row[k + "_ns"]) for k in base["MARKS"]}
        stats = base["intervals"](t, row, release=False, model=model)
        begin = integer(row["timed_begin_ns"])
        need(previous < t["begin"] < t["drained"] and t["resumed"] < t["first"]
             and t["first_settled"] < begin < integer(row["timed_end_ns"])
             == t["end"] <= integer(end_ns), "phase boundaries")
        previous = t["end"]
        windows[slot] = t["sampled"], t["resume"]
        need(integer(row["width"]) == width and integer(row["timed_batches"]) == 32 // width
             and integer(row["timed_completed"]) == 32, "unequal measured work")
        duration, scan = integer(row["timed_ns"]), integer(row["scan_wall_ns"])
        need(duration == t["end"] - begin and 0 < scan <= duration, "scanner interval")
        need(type(row["samples"]) is list and len(row["samples"]) == 3, "missing samples")
        for sample in row["samples"]:
            fields(sample, "context stream total_bytes free_bytes resident".split())
            ids = tuple(integer(sample[k]) for k in ("context", "stream", "total_bytes"))
            if identity is None:
                identity = ids
            need(ids == identity and sample["resident"] is True
                 and 2048 << 20 <= integer(sample["free_bytes"]) <= ids[2], "residency")
        report[name] = dict(width=width, timed_ns=duration, scan_wall_ns=scan,
                            outside_scan_ns=duration-scan, ack_ns=stats["signal_to_ack_ns"],
                            local_th_s=None if model else HASHES/(1000*duration))
    if not model:
        need(contexts is not None, "missing physical observations")
        held = base["held_memory"](contexts, pid=pid, start_ns=start_ns, end_ns=end_ns,
                                   loaded=obj["first"]["begin_ns"], windows=windows,
                                   finished=previous, total_bytes=identity[2])
        for slot, name in zip(base["ARMS"], ("first", "second")):
            report[name]["held"] = held[slot]
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path)
    parser.add_argument("--contexts", type=Path, required=True)
    parser.add_argument("--pid", type=int, required=True)
    parser.add_argument("--start-ns", type=int, required=True)
    parser.add_argument("--end-ns", type=int, required=True)
    parser.add_argument("--widths", type=int, nargs=2, required=True)
    args = parser.parse_args()
    with args.trace.open("rb") as trace, args.contexts.open("rb") as ctx:
        print(json.dumps(check(trace.read(8193), pid=args.pid, start_ns=args.start_ns,
                               end_ns=args.end_ns, widths=args.widths, contexts=ctx),
                         sort_keys=True))
