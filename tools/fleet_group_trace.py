"""Offline diagnostic for two closed synthetic streams. Python 3.10+, stdlib."""

import hashlib
import itertools
import json
import re
import sys
from collections import Counter
from pathlib import Path

__all__ = ("Invalid", "diagnose")


class Invalid(ValueError):
    """Continuity or identity could not be established."""


def need(condition, reason):
    if not condition:
        raise Invalid(reason)


def parse(blob, digest):
    need(
        type(digest) is str and type(blob) is bytes and hashlib.sha256(blob).hexdigest() == digest,
        "digest",
    )

    def unique(pairs):
        obj = dict(pairs)
        need(len(obj) == len(pairs), "duplicate_field")
        return obj

    try:
        return json.loads(blob.decode("utf-8"), object_pairs_hook=unique)
    except (ValueError, RecursionError) as exc:
        raise Invalid("encoding") from exc


def check(obj, names, numbers, other=""):
    need(
        type(obj) is dict and obj.keys() == set((names + " " + numbers + " " + other).split()),
        "fields",
    )
    for k in names.split():
        need(type(obj[k]) is str and re.fullmatch(r"[A-Za-z0-9._-]{1,96}", obj[k]), "label")
    for k in numbers.split():
        need(type(obj[k]) is int and 0 <= obj[k] < 2**63, "integer")


def key(row):
    return row["generation"], row["attempt"]


def _read_source(role, blob, book, plan):
    seal = book[role]
    check(seal, "instance clock sha256", "records lost breaks start_ns end_ns max_gap_ns")
    need(seal["lost"] == seal["breaks"] == 0, "loss_or_clock_break")
    rows = parse(blob, seal["sha256"])
    need(type(rows) is list and len(rows) == seal["records"], "stream_count")
    # Check the writer's original order before demultiplexing. Never sort or rebase.
    prev = seal["start_ns"]
    bound = seal["max_gap_ns"]
    streams = {k: [] for k in plan}
    for seq, row in enumerate(rows, 1):
        check(
            row,
            "capture role instance clock generation binding outcome",
            "seq ns attempt step " + ("m s" if role == "engine" else "seen"),
            "num_nans_in_logits" if role == "engine" else "f string_matched",
        )
        if role == "engine":
            nans = row["num_nans_in_logits"]
            need(nans is None or (type(nans) is int and 0 <= nans < 2**63), "integer")
        else:
            width = row["f"]
            match = row["string_matched"]
            need(width is None or (type(width) is int and 0 <= width < 2**63), "integer")
            need(match is None or type(match) is bool, "match_type")
        need(
            row["capture"] == book["capture"]
            and row["role"] == role
            and row["instance"] == seal["instance"]
            and row["clock"] == seal["clock"],
            "source",
        )
        need(row["seq"] == seq, "source_sequence")
        need(0 < row["ns"] - prev <= bound, "local_clock")
        prev = row["ns"]
        need(key(row) in plan, "unknown_series")
        streams[key(row)].append(row)
    need(0 <= seal["end_ns"] - prev <= bound and bound > 0, "clock_tail")
    return streams


def _grouped(rows, width):
    active = [r for r in rows if r[width] > 0]
    # Called separately for a single verified writer, clock, generation and attempt.
    pauses = Counter(b["ns"] - a["ns"] for a, b in itertools.pairwise(active))
    return {
        "nonempty_groups": len(active),
        "group_pairs": sum(pauses.values()),
        "group_width_counts": dict(Counter(r[width] for r in active)),
        "group_pause_counts_ns": dict(pauses),
    }


def _reconcile(plan, engine, processor, *, conflicted):
    need(len(engine) == plan["steps"] and len(processor) == plan["observations"], "series_count")
    need(not conflicted, "attempt_binding")
    if not engine:
        need(
            not processor and plan["total_m"] == plan["total_s"] == plan["usage_f"] == 0,
            "empty_attempt_totals",
        )
        need(plan["final"] in ("error", "cancel", "gone"), "no_output")
    if plan["final"] in ("error", "cancel", "gone"):
        raise Invalid(plan["final"])
    need(plan["final"] in ("stop", "length", "string"), "unsuccessful")
    pos = 0
    terminal = None
    for ordinal, e in enumerate(engine, 1):
        need(terminal is None, "after_terminal")
        need(e["step"] == ordinal, "engine_step")
        m, s, state = e["m"], e["s"], e["outcome"]
        need(0 <= s <= m <= 6, "engine_width")
        nans = e["num_nans_in_logits"]
        need(nans in (None, 0), "corrupt_logits")
        if state in ("empty", "drop"):
            need(s == 0 and (state == "drop" or m == 0), "zero_step")
            continue
        need(state in ("run", "stop", "length") and s > 0, "engine_outcome")
        need(nans is not None, "unobserved_logits")
        need(state != "run" or m == s, "unexplained_engine_cut")
        need(pos < len(processor), "missing_processor")
        p = processor[pos]
        pos += 1
        need(p["step"] == ordinal, "processor_step")
        need(p["seen"] == s and p["f"] is not None and p["f"] <= s, "processor_width")
        result = p["outcome"]
        if p["string_matched"] is True:
            need(result == "stop", "processor_outcome")
            result = "string"
        else:
            need(
                p["string_matched"] is False and result == state and p["f"] == s,
                "processor_outcome",
            )
        if result != "run":
            terminal = result
    need(pos == len(processor), "surplus_processor")
    need(terminal == plan["final"], "terminal")
    # A local string match on an open engine requires independently confirmed close.
    last = engine[-1]["outcome"]
    closure = "string_cancel" if last == "run" else last
    need(plan["engine_close"] == closure, "engine_close")
    need(
        sum(e["m"] for e in engine) == plan["total_m"]
        and sum(e["s"] for e in engine) == plan["total_s"]
        and sum(p["f"] for p in processor) == plan["usage_f"],
        "totals",
    )
    need(plan["usage_f"] > 0, "no_output")
    # No timing is released before both sides and the external totals agree.
    return {
        "final": terminal,
        "total_m": plan["total_m"],
        "total_s": plan["total_s"],
        "total_f": plan["usage_f"],
        "empty_steps": sum(e["outcome"] == "empty" for e in engine),
        "dropped_steps": sum(e["outcome"] == "drop" for e in engine),
        "engine_groups": _grouped(engine, "s"),
        "processor_groups": _grouped(processor, "f"),
    }


def diagnose(control, engine, processor, *, trusted_sha256):
    """Bytes in original order. Caller supplies an independently trusted control digest."""
    book = parse(control, trusted_sha256)
    check(book, "schema capture", "", "engine processor series")
    need(book["schema"] == "grouptrace.synthetic.control.v2", "schema")
    need(type(book["series"]) is list and book["series"], "plan")
    plan = {}
    bindings = {}
    for spec in book["series"]:
        check(
            spec,
            "generation binding final engine_close",
            "attempt steps observations total_m total_s usage_f",
        )
        need(
            spec["attempt"] > 0 and key(spec) not in plan and spec["binding"] not in bindings,
            "plan_key",
        )
        bindings[spec["binding"]] = key(spec)
        plan[key(spec)] = spec
    left = _read_source("engine", engine, book, plan)
    right = _read_source("processor", processor, book, plan)
    need(
        all(book["engine"][k] != book["processor"][k] for k in ("instance", "clock")),
        "source_alias",
    )
    # A conflicting observation implicates both the named attempt and the
    # owner of its binding, even if it occurs only in a failed series.
    conflicts = set()
    for stream in (left, right):
        for k, rows in stream.items():
            for row in rows:
                owner = bindings.get(row["binding"])
                if owner != k:
                    conflicts.add(k)
                    if owner is not None:
                        conflicts.add(owner)

    complete, incomplete = [], []
    for k, spec in plan.items():
        labels = {"generation": k[0], "attempt": k[1]}
        try:
            stats = _reconcile(spec, left[k], right[k], conflicted=k in conflicts)
        except Invalid as exc:
            incomplete.append(dict(**labels, reason=str(exc)))
        else:
            complete.append(dict(**labels, **stats))
    return {
        "schema": "diagnostic.group-pause-histograms.v1",
        "capture": book["capture"],
        "complete": complete,
        "incomplete": incomplete,
    }


if __name__ == "__main__":
    if len(sys.argv) != 5:
        raise SystemExit("fleet_group_trace.py CONTROL_SHA256 CONTROL ENGINE PROCESSOR")
    try:
        report = diagnose(*(Path(f).read_bytes() for f in sys.argv[2:]), trusted_sha256=sys.argv[1])
    except Invalid as exc:
        raise SystemExit("Invalid capture (" + str(exc) + ")") from None
    except OSError:
        raise SystemExit("Cannot read capture") from None
    print(json.dumps(report, sort_keys=True, indent=2))
