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


def _inner_intervals(row):
    intervals = row.get("intervals_ns")
    error_ns = row.get("error_ns")
    if not isinstance(intervals, (tuple, list)) or type(error_ns) is not int or error_ns < 0:
        return []
    result = []
    for pair in intervals:
        if not isinstance(pair, (tuple, list)) or len(pair) != 2:
            return []
        start, end = pair
        if type(start) is not int or type(end) is not int or start < 0 or end <= start:
            return []
        start += error_ns
        end -= error_ns
        if start >= end:
            return []
        result.append((start, end))
    return result


def _contained(interval, coverings):
    start, end = interval
    return any(left <= start and end <= right for left, right in coverings)


def _valid_sm(evidence, rank, summary_row, decode_id, trace_id, clock_id,
              trace_sha256, gpu_ids):
    if (summary_row is None
            or not all(type(value) is str and value.strip()
                       for value in (decode_id, trace_id, clock_id))
            or not isinstance(gpu_ids, dict) or not gpu_ids
            or any(type(value) is not str or not value.strip()
                   for value in gpu_ids.values())
            or len(set(gpu_ids.values())) != len(gpu_ids)
            or rank not in gpu_ids
            or not isinstance(evidence, dict) or rank not in evidence
            or type(trace_sha256) is not str or len(trace_sha256) != 64
            or any(character not in "0123456789abcdef" for character in trace_sha256)):
        return None
    row = evidence[rank]
    kernel_ids = row.get("kernel_ids")
    if (row.get("decode_id") != decode_id or row.get("trace_id") != trace_id
            or row.get("clock_id") != clock_id
            or row.get("trace_sha256") != trace_sha256
            or row.get("gpu_uuid") != gpu_ids[rank]
            or not isinstance(kernel_ids, (tuple, list)) or len(kernel_ids) != 2
            or not all(type(kernel) is str and kernel.strip() for kernel in kernel_ids)
            or kernel_ids[0] == kernel_ids[1]):
        return None
    intervals = _inner_intervals(row)
    if not intervals:
        return None
    if any(not _contained(interval, summary_row["intervals_ns"]) for interval in intervals):
        return None
    return intervals


def _common_interval(intervals):
    if not intervals:
        return None
    start = max(start for start, _end in intervals)
    end = min(end for _start, end in intervals)
    return (start, end) if start < end else None


def classify_summary(summary, *, decode_id, trace_id, clock_id,
                     observed=None, hardware_evidence=None,
                     trace_sha256=None, gpu_ids=None):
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

    sm_intervals = {}
    for rank, row in summary["by_rank"].items():
        status = _status(row)
        intervals = None
        if status == "overlap":
            intervals = _valid_sm(hardware_evidence, rank, row, decode_id, trace_id,
                                  clock_id, trace_sha256, gpu_ids)
        sm_intervals[rank] = intervals
        per_gpu[rank] = dict(status=status,
                             lower_ns=None if row is None else row["lower_ns"],
                             upper_ns=None if row is None else row["upper_ns"],
                             hardware="confirmed" if intervals is not None else "unknown",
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
        all_intervals = [interval for intervals in sm_intervals.values()
                         for interval in intervals]
        common_interval = _common_interval(all_intervals)
        if (common_interval is not None
                and _contained(common_interval, common["intervals_ns"])):
            hardware = "confirmed"
    return dict(per_gpu=per_gpu, joint=joint, hardware=hardware,
                reason=None, pool_accepted_work=None)
