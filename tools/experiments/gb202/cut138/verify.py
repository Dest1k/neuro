# SPDX-License-Identifier: MIT
"""Check one CUT138 interruption pair offline after journal verification."""
import argparse
import json
from pathlib import Path
import runpy

base = runpy.run_path(str(Path(__file__).resolve().parents[1] / "buffer17/verify.py"))
need, integer, fields = (base[k] for k in ("need", "integer", "fields"))
ARM_FIELDS = (base["COUNTS"] + base["ALLOCS"] + [k + "_ns" for k in base["MARKS"]]
              + ["pending", "samples", "width", "prefix"])


def check(raw, *, width, prefix, pid, start_ns, end_ns, contexts=None, model=False):
    need(type(raw) is bytes and 0 < len(raw) <= 8192 and raw.endswith(b"\n")
         and raw.count(b"\n") == 1 and b"\r" not in raw, "expected one trace")
    obj = json.loads(raw, object_pairs_hook=base["record"])
    fields(obj, "schema backend pid cut_index shape first second".split())
    need(obj["schema"] == "neuro.cut138.v1" and
         obj["backend"] == ("host-model" if model else "sm120"), "wrong backend")
    need(integer(obj["pid"]) == integer(pid) > 0 and integer(obj["cut_index"]) == 16
         and type(obj["shape"]) is list and list(map(integer, obj["shape"])) ==
         [1536, 5120, 4096], "unexpected job")
    need(integer(width) in (2, 4, 8, 16) and 1 <= integer(prefix) < width,
         "invalid interruption position")

    previous = integer(start_ns)
    windows, report = {}, {"backend": obj["backend"]}
    identity = None
    # BUFFER17's slot names only identify the two observation windows.
    arms = (("first", 2, 1), ("second", width, prefix))
    for slot, (name, size, done) in zip(base["ARMS"], arms):
        row = obj[name]
        fields(row, ARM_FIELDS)
        need(integer(row["width"]) == size and integer(row["prefix"]) == done,
             "unexpected batch or prefix")
        cancelled = size - done
        completed = 64 - cancelled
        # A single refused pull cancels the entire reserved suffix.
        need(row["pending"] is True and [integer(row[k]) for k in base["COUNTS"]]
             == [16 + size, 64, completed, completed, cancelled, 1], "interrupted suffix")
        t = {k: integer(row[k + "_ns"]) for k in base["MARKS"]}
        # The 18/19 labels always denote the first two positions after resume.
        stats = base["intervals"](t, row, release=False, model=model)
        need(previous < t["begin"] < t["drained"] and t["resumed"] < t["first"]
             and t["first_settled"] < t["end"] <= integer(end_ns), "phase boundaries")
        previous = t["end"]
        windows[slot] = t["sampled"], t["resume"]
        need(type(row["samples"]) is list and len(row["samples"]) == 3, "missing samples")
        for sample in row["samples"]:
            fields(sample, "context stream total_bytes free_bytes resident".split())
            ids = tuple(integer(sample[k]) for k in ("context", "stream", "total_bytes"))
            if identity is None:
                identity = ids
            need(ids == identity and sample["resident"] is True
                 and 2048 << 20 <= integer(sample["free_bytes"]) <= ids[2], "residency")
        report[name] = dict(width=size, prefix=done, cancelled=cancelled, **stats)
    if not model:
        need(contexts is not None, "missing physical observations")
        held = base["held_memory"](contexts, pid=pid, start_ns=start_ns, end_ns=end_ns,
                                   loaded=obj["first"]["begin_ns"], windows=windows,
                                   finished=previous, total_bytes=identity[2])
        for slot, (name, _, _) in zip(base["ARMS"], arms):
            report[name]["held"] = held[slot]
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path)
    parser.add_argument("--contexts", type=Path, required=True)
    parser.add_argument("--pid", type=int, required=True)
    parser.add_argument("--start-ns", type=int, required=True)
    parser.add_argument("--end-ns", type=int, required=True)
    parser.add_argument("--width", type=int, required=True)
    parser.add_argument("--prefix", type=int, required=True)
    args = parser.parse_args()
    with args.trace.open("rb") as trace, args.contexts.open("rb") as ctx:
        print(json.dumps(check(trace.read(8193), pid=args.pid, start_ns=args.start_ns,
                               end_ns=args.end_ns, width=args.width, prefix=args.prefix,
                               contexts=ctx), sort_keys=True))
