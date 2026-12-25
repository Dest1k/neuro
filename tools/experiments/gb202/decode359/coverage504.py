# SPDX-License-Identifier: MIT
"""Offline reader504 timing only. No admission, action or acceptance interface.

Caller checks the raw file digest, operation, common host/boot, generation,
verified client, drain and close. ns is relative to sent_ns (BOOTTIME).
Callback intervals never establish GPU execution or timestamp missing steps.
"""
from collections import Counter


def check(ok, why):
    if not ok:
        raise ValueError(why)


def number(n):
    check(type(n) is int and n >= 0, "missing or invalid integer")
    return n


def evaluate(record, *, generation, clock, sent_ns, ns, ttl_ns=350_000_000):
    """Raise on invalid/insufficient evidence. TTL applies through client EOF."""
    header, *slices, end = record
    check(slices and end == {"event": "end", "state": "HOLD"}, "no closed record")
    check(header["event"] == "bound" and header["state"] == "HOLD"
          and number(header["generation"]) == number(generation) > 0, "binding")
    origin = number(header["origin_monotonic_ns"])
    first, last, eof = (number(ns[k]) for k in ("content_first_ns", "content_last_ns", "eof_ns"))
    check(0 < first <= last <= eof and number(ttl_ns) > 0, "client interval")
    a, b = clock["before"], clock["after"]
    offsets = []
    for c in (a, b):
        m = number(c["monotonic_ns"])
        lo, hi = number(c["boot_before_ns"]), number(c["boot_after_ns"])
        check(lo <= hi, "clock sample")
        offsets.append((m - hi, m - lo))
    check(a["boot_after_ns"] <= number(sent_ns) < sent_ns + eof <= b["boot_before_ns"]
          and max(x for x, _ in offsets) <= min(y for _, y in offsets), "clock discontinuity")
    early = sent_ns - origin + min(x for x, _ in offsets)
    late = sent_ns - origin + max(y for _, y in offsets)
    check(early > 0, "capture bound after send")
    previous = indexed = iteration = None
    elapsed = source = 0
    phases = Counter()
    terminal = False
    for s in slices:
        check(s["schema"] == "reader504.v1" and s["outcome"] == "deadline"
              and s["state"] == "HOLD" and number(s["ttl_ns"]) == ttl_ns
              and number(s["omitted_runs"]) == number(s["iteration_gaps"]) == 0, "bad slice")
        received = number(s["first_received_ns"])
        check(elapsed <= number(s["slice_start_ns"]) <= received <= number(s["elapsed_ns"]), "slice times")
        if previous is None:
            check(received <= early + first, "first callback not fresh by first text")
        else:
            check(received < previous, "expiry between slices")
        elapsed = s["elapsed_ns"]
        previous = number(s["last_expiry_ns"])
        check(s["tail_expired"] is (elapsed >= previous)
              and number(s["expiries"]) == int(s["tail_expired"]), "internal expiry")
        counts = Counter()
        for r in s["callback_runs"]:
            p = r["phase"]
            start, source_end = number(r["first_ns"]), number(r["last_ns"])
            check(source <= start <= source_end <= elapsed and start >= late
                  and number(r["count"]) > 0, "callback order")
            if p in ("details:no_timestamp", "empty:no_details"):
                check(start > late + last, "untimed event inside visible generation")
                terminal = True
            else:
                check(not terminal and p in ("prefill", "mixed", "decode"), "unknown phase")
            counts[p] += r["count"]
            source = source_end
        check(counts and dict(counts) == s["phases"] and sum(counts.values()) == number(s["packets"])
              and s["callback_runs"][0]["first_ns"] <= received < previous <= source + ttl_ns,
              "callback evidence")
        if not phases:
            check(s["callback_runs"][0]["phase"] == "prefill", "missing prefill")
        phases.update(counts)
        lo, hi, expiry = s["first_iteration"], s["last_iteration"], s["last_indexed_expiry_ns"]
        active = s["packets"] - counts["empty:no_details"]
        if lo is None:
            check(not active and hi is None and expiry is None, "missing iteration")
        else:
            check(active == number(hi) - number(lo) + 1 > 0
                  and (iteration is None or lo == iteration + 1), "iteration gap")
            iteration, indexed = hi, number(expiry)
            check(received < indexed <= source + ttl_ns
                  and (counts["empty:no_details"] or indexed == previous), "indexed expiry")
    check(phases["decode"] and indexed is not None, "missing decode")
    margin = min(previous, indexed) - (late + eof)
    check(margin > 0, "expiry before or at EOF")
    return dict(phases=dict(phases), eof_ttl_margin_ns=margin,
                tail_expired_after_eof=slices[-1]["tail_expired"])
