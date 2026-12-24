# SPDX-License-Identifier: MIT
"""Classify kernels359 intervals without claiming post-summary SM attestation."""

_RANKS = ("0", "1", "2", "3")


def _status(row):
    if row is None:
        return "unknown"
    if row["lower_ns"] > 0:
        return "overlap"
    if row["upper_ns"] == 0:
        return "no-overlap"
    return "unknown"


def _evidence_status(hardware_evidence, trace_sha256, gpu_ids):
    if hardware_evidence is not None or trace_sha256 is not None or gpu_ids is not None:
        return "unbound"
    return "unavailable"


def classify_summary(summary, *, decode_id, trace_id, clock_id,
                     observed=None, hardware_evidence=None,
                     trace_sha256=None, gpu_ids=None):
    evidence_status = _evidence_status(hardware_evidence, trace_sha256, gpu_ids)
    observed = observed or {}
    identity_mismatch = any(
        key in observed and observed[key] != expected
        for key, expected in (("decode_id", decode_id), ("trace_id", trace_id),
                              ("clock_id", clock_id)))
    by_rank = summary["by_rank"]
    if set(by_rank) != set(_RANKS):
        per_gpu = {}
        for rank in _RANKS:
            row = by_rank.get(rank)
            per_gpu[rank] = dict(status="unknown",
                                 lower_ns=None if row is None else row["lower_ns"],
                                 upper_ns=None if row is None else row["upper_ns"],
                                 intervals_ns=None if row is None else row["intervals_ns"],
                                 hardware="unknown", reason="rank-coverage")
        return dict(per_gpu=per_gpu,
                    joint=dict(status="unknown", lower_ns=None, upper_ns=None,
                               intervals_ns=None, reason="rank-coverage"),
                    hardware="unknown", hardware_reason="source-binding-unavailable",
                    hardware_evidence_status=evidence_status,
                    reason="rank-coverage", pool_accepted_work=None)
    per_gpu = {}
    if identity_mismatch:
        for rank in by_rank:
            per_gpu[rank] = dict(status="unknown", lower_ns=None, upper_ns=None,
                                 intervals_ns=None, hardware="unknown",
                                 reason="identity-or-clock")
        return dict(per_gpu=per_gpu,
                    joint=dict(status="unknown", lower_ns=None, upper_ns=None,
                               intervals_ns=None, reason="identity-or-clock"),
                    hardware="unknown", hardware_reason="source-binding-unavailable",
                    hardware_evidence_status=evidence_status,
                    reason="identity-or-clock", pool_accepted_work=None)

    per_gpu = {}
    for rank, row in by_rank.items():
        per_gpu[rank] = dict(status=_status(row),
                             lower_ns=None if row is None else row["lower_ns"],
                             upper_ns=None if row is None else row["upper_ns"],
                             intervals_ns=None if row is None else row["intervals_ns"],
                             hardware="unknown",
                             reason=summary.get("unknown", {}).get(rank))

    common = summary["all_four"]
    if summary.get("unknown"):
        joint = dict(status="unknown",
                     lower_ns=None if common is None else common["lower_ns"],
                     upper_ns=None if common is None else common["upper_ns"],
                     intervals_ns=None if common is None else common["intervals_ns"],
                     reason="incomplete-evidence")
    else:
        joint = dict(status=_status(common),
                     lower_ns=None if common is None else common["lower_ns"],
                     upper_ns=None if common is None else common["upper_ns"],
                     intervals_ns=None if common is None else common["intervals_ns"],
                     reason=None)
    return dict(per_gpu=per_gpu, joint=joint, hardware="unknown",
                hardware_reason="source-binding-unavailable",
                hardware_evidence_status=evidence_status,
                reason=None, pool_accepted_work=None)
