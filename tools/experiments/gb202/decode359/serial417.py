# SPDX-License-Identifier: MIT
"""Offline description of two SINGLE acceptance requests, observer then Q.

The operator authenticates the operation, both activations, the plans, the
client exits and final service acceptance separately. No I/O, authorization,
individual ITL, causal estimate, pilot score or inference about GPU overlap.
"""
from control_witness import CohortPlan
from quality359 import require
from service414 import stream_report


def _groups(report):
    """Report gaps only when usage and all content groups agree."""
    result = dict(groups=None, p95_gap_ns=None, worst_gap_ns=None)
    if ("reasoning_first_ns" in report or type(report.get("reasoning_tokens")) is not int
            or report["reasoning_tokens"] != 0):
        return result
    stamps = report.get("chunk_ns")
    samples = report.get("usage_samples")
    if type(stamps) is not list or not stamps or type(samples) is not list:
        return result
    if not all(type(v) is int for v in stamps):
        return result
    if not all(type(p) in (list, tuple) and len(p) == 2 and
               type(p[0]) is int and type(p[1]) is int for p in samples):
        return result
    if (len(samples) != len(stamps) + 1 or samples[0][1] != 0
            or samples[-1][1] != report["completion_tokens"]
            or stamps != [t for t, _ in samples[1:]]
            or stamps[0] != report["content_first_ns"]
            or stamps[-1] != report["content_last_ns"]
            or not report["headers_ns"] < samples[0][0]
            or not all(t < u and n < m for (t, n), (u, m) in zip(samples, samples[1:]))):
        return result
    gaps = sorted(y - x for x, y in zip(stamps, stamps[1:]))
    result["groups"] = len(stamps)
    if gaps:
        result.update(p95_gap_ns=gaps[(95 * len(gaps) - 1) // 100], worst_gap_ns=gaps[-1])
    return result


def describe(event, entry):
    """One original event, including its client exit time, before postchecks."""
    r = stream_report(event, entry)
    keys = ("start_ns", "headers_sent_ns", "interim_ns", "body_ns", "sent_ns",
            "headers_ns", "content_first_ns", "usage_ns", "done_ns",
            "body_end_ns", "eof_ns", "finish_ns")
    times = [r[k] for k in keys] + [event["at"]]
    require(all(type(t) is int and t > 0 for t in times))
    require(all(a < b for a, b in zip(times, times[1:])))
    require(type(r["content_last_ns"]) is int and type(r["finish_reason_ns"]) is int and
            r["content_first_ns"] <= r["content_last_ns"] <= r["finish_reason_ns"] < r["usage_ns"])
    cache = r.get("cached_tokens")
    require(cache is None or type(cache) is int and 0 <= cache <= r["prompt_tokens"])
    full = r["finish_ns"] - r["start_ns"]
    return dict(cached_tokens=cache, ttfc_ns=r["content_first_ns"] - r["start_ns"],
                continue_to_body_ns=r["body_ns"] - r["interim_ns"],
                sent_to_first_ns=r["content_first_ns"] - r["sent_ns"],
                full_ns=full, delivered_tps=r["completion_tokens"] * 10**9 / full,
                **_groups(r))


def summarize(events, plans, *, verified, same_recipe):
    """Require one pair from the same verified serial operation.

    same_recipe covers actual warm state, TP4, instrumentation and payload
    (apart from correlation IDs) as well as clean Q and observer identities.
    """
    require(verified is True and set(events) == set(plans) == {"OBS", "Q"})
    frozen = CohortPlan([plans["OBS"], plans["Q"]])
    rows = {role: describe(events[role], frozen.entries[plans[role]["rid"]])
            for role in ("OBS", "Q")}
    require(events["OBS"]["at"] < events["Q"]["report"]["start_ns"])
    obs, clean = rows["OBS"], rows["Q"]
    delta = None
    if (same_recipe is True and clean["cached_tokens"] is not None
            and clean["cached_tokens"] == obs["cached_tokens"]):
        delta = {k: obs[k] - clean[k] if None not in (obs[k], clean[k]) else None
                 for k in obs if k != "cached_tokens"}
    return dict(scope="serial_acceptance_only", order=["OBS", "Q"], measurements=rows,
                observer_minus_q=delta, pilot_within_bounds=None, tail_acceptance=None)


def captures(records, *, seal, activations, plans, verified, same_recipe):
    """Match Sol's private capture rows to the independent operation and accepted roles."""
    require(type(seal) is str and seal and set(records) == set(activations) == {"OBS", "Q"})
    events = {}
    seen = set()
    for role, record in records.items():
        cid, inv = activations[role]
        require(all(type(v) is str and v and v not in seen for v in (cid, inv)))
        seen.update((cid, inv))
        require(record["target"] == role and record["seal"] == seal
                and (record["cid"], record["inv"]) == (cid, inv)
                and record["plan"] == plans[role] and record["partial"] is False)
        events[role] = record["event"]
    return summarize(events, plans, verified=verified, same_recipe=same_recipe)


def phase_bounds(record, lines, *, align, domain, verified):
    """For the verified OBS only. Missing clock provenance never erases client metrics.

    Pass ALIGN416's analyze_client_window and the independent common clock
    domain attestation. Derive the origin from the same unmodified KIT1 lines.
    """
    import json
    unknown = dict(status="unknown", attribution="unknown")
    if verified is not True or type(domain) is not str or not domain.strip():
        return unknown
    require(record["target"] == "OBS" and record["partial"] is False)
    report = stream_report(record["event"], record["plan"])
    clocks = record.get("clocks")
    if type(clocks) is not dict:
        return unknown
    pairs = {}
    for key in ("before", "after"):
        pair = clocks.get(key)
        if type(pair) is not dict or pair.get("domain", domain) != domain:
            return unknown
        pairs[key] = dict(pair, domain=domain)
    raw = [line for line in lines if line.strip()]
    if not raw:
        return unknown
    first = json.loads(raw[0])
    require(first.get("event") == "bound")
    return align(raw, client_start_ns=report["body_ns"], client_end_ns=report["eof_ns"],
                 origin_monotonic_ns=first["origin_monotonic_ns"], **pairs)
