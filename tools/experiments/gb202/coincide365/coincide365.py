# SPDX-License-Identifier: MIT
"""Classify kernels359 intervals without replacing its overlap calculator."""


def _status(row):
    if row is None:
        return "unknown"
    if row["lower_ns"] > 0:
        return "overlap"
    if row["upper_ns"] == 0:
        return "no-overlap"
    return "unknown"


def _sm_valid(evidence, rank, decode_id, trace_id, clock_id):
    if not isinstance(evidence, dict) or rank not in evidence:
        return False
    row = evidence[rank]
    kernel_ids = row.get("kernel_ids")
    return (type(row.get("sm_overlap_ns")) is int and row["sm_overlap_ns"] > 0
            and row.get("decode_id") == decode_id and row.get("trace_id") == trace_id
            and row.get("clock_id") == clock_id
            and isinstance(kernel_ids, (tuple, list)) and len(kernel_ids) == 2
            and all(type(kernel) is str and kernel.strip() for kernel in kernel_ids)
            and kernel_ids[0] != kernel_ids[1])


def classify_summary(summary, *, decode_id, trace_id, clock_id,
                     observed=None, hardware_evidence=None):
    observed = observed or {}
    identity_mismatch = any(
        key in observed and observed[key] != expected
        for key, expected in (("decode_id", decode_id), ("trace_id", trace_id),
                              ("clock_id", clock_id)))
    per_gpu = {}
    joint = dict(status="unknown", lower_ns=None, upper_ns=None,
                 reason="identity-or-clock" if identity_mismatch else None)
    if identity_mismatch:
        for rank in summary["by_rank"]:
            per_gpu[rank] = dict(status="unknown", lower_ns=None, upper_ns=None,
                                 hardware="unknown", reason="identity-or-clock")
        return dict(per_gpu=per_gpu, joint=joint, hardware="unknown",
                    reason="identity-or-clock", pool_accepted_work=None)

    for rank, row in summary["by_rank"].items():
        status = _status(row)
        hardware = "unknown"
        if status == "overlap" and _sm_valid(
                hardware_evidence, rank, decode_id, trace_id, clock_id):
            hardware = "confirmed"
        per_gpu[rank] = dict(status=status,
                             lower_ns=None if row is None else row["lower_ns"],
                             upper_ns=None if row is None else row["upper_ns"],
                             hardware=hardware,
                             reason=summary.get("unknown", {}).get(rank))

    common = summary["all_four"]
    if summary.get("unknown"):
        joint = dict(status="unknown",
                     lower_ns=None if common is None else common["lower_ns"],
                     upper_ns=None if common is None else common["upper_ns"],
                     reason="incomplete-evidence")
    else:
        joint = dict(status=_status(common),
                     lower_ns=None if common is None else common["lower_ns"],
                     upper_ns=None if common is None else common["upper_ns"],
                     reason=None)
    hardware = "unknown"
    if (joint["status"] == "overlap"
            and all(row["hardware"] == "confirmed" for row in per_gpu.values())):
        hardware = "confirmed"
    return dict(per_gpu=per_gpu, joint=joint, hardware=hardware,
                reason=None, pool_accepted_work=None)
