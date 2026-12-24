# SPDX-License-Identifier: MIT
"""CPU-only DeepSeek-priority duty and grouped evidence contracts."""
from math import ceil, isfinite


class DutyController:
    def __init__(self, ranks, *, reserve_mib=0):
        if not ranks or len(set(ranks)) != len(ranks):
            raise ValueError("invalid ranks")
        if reserve_mib < 0:
            raise ValueError("negative reserve")
        self.ranks = tuple(ranks)
        self.reserve_mib = reserve_mib
        self.accepted_work = 0
        self.epoch = 0
        self._active = {}
        self._blocked = False

    def start(self, rank, now_ns, *, required_mib, free_mib):
        if rank not in self.ranks:
            raise ValueError("unknown rank")
        if required_mib < 0 or free_mib < 0 or now_ns < 0:
            raise ValueError("negative input")
        if self._blocked:
            return "deepseek-priority"
        if rank in self._active:
            return "rank-busy"
        if required_mib + self.reserve_mib > free_mib:
            return "memory"
        self._active[rank] = now_ns
        return "started"

    def complete(self, rank, now_ns, *, accepted_work):
        started_ns = self._active.pop(rank)
        if now_ns < started_ns or accepted_work < 0:
            self._active[rank] = started_ns
            raise ValueError("invalid completion")
        self.accepted_work += accepted_work
        return "completed"

    def demand(self):
        self.epoch += 1
        self._blocked = True

    def clear(self, fresh):
        if fresh() is not True:
            return False
        self.epoch += 1
        self._blocked = False
        return True


def _merged(intervals):
    ordered = sorted(intervals)
    result = []
    for start, end in ordered:
        if type(start) is not int or type(end) is not int or start < 0 or end <= start:
            raise ValueError("invalid interval")
        if result and start < result[-1][1]:
            result[-1] = (result[-1][0], max(end, result[-1][1]))
        else:
            result.append((start, end))
    return result


def overlap_proof(expected_ranks, records, *, domain):
    if not expected_ranks or len(set(expected_ranks)) != len(expected_ranks):
        raise ValueError("invalid expected ranks")
    if not domain:
        raise ValueError("missing clock domain")
    if set(records) != set(expected_ranks):
        return dict(accepted=False, reason="rank-coverage", overlap_ns={})
    overlaps = {}
    for rank in expected_ranks:
        record = records[rank]
        engine = _merged(record["engine"])
        mining = _merged(record["mining"])
        total = 0
        for engine_start, engine_end in engine:
            for mining_start, mining_end in mining:
                total += max(0, min(engine_end, mining_end) - max(engine_start, mining_start))
        overlaps[rank] = total
    accepted = all(value > 0 for value in overlaps.values())
    return dict(accepted=accepted,
                reason=None if accepted else "no-per-rank-overlap",
                overlap_ns=overlaps)


def _percentile(values, fraction):
    ordered = sorted(values)
    return ordered[ceil(fraction * len(ordered)) - 1]


def _stream_metrics(stream, tau_ns):
    first = stream["first_content_ns"]
    completion = stream["completion_ns"]
    groups = stream["group_lengths"]
    gaps = stream["gaps_ns"]
    usage = stream["usage_output_tokens"]
    if (type(first) is not int or type(completion) is not int
            or first < 0 or completion < first):
        raise ValueError("invalid request timing")
    if not groups or any(type(value) is not int or value <= 0 for value in groups):
        raise ValueError("invalid DSpark groups")
    if type(usage) is not int or usage <= 0 or sum(groups) != usage:
        raise ValueError("DSpark length mismatch")
    if len(gaps) != len(groups) - 1 or not gaps:
        raise ValueError("unknown cadence")
    if any(type(gap) is not int or gap < 0 for gap in gaps) or sum(gaps) <= 0:
        raise ValueError("unknown cadence")
    stall_ns = sum(max(0, gap - tau_ns) for gap in gaps)
    return dict(first_content_ns=first, completion_ns=completion,
                gap_p95_ns=_percentile(gaps, 0.95),
                gap_p99_ns=_percentile(gaps, 0.99),
                max_gap_ns=max(gaps), stall_fraction=stall_ns / sum(gaps),
                output_tokens=usage)


def _over_limit(candidate, baseline, limit):
    return candidate > baseline * limit if baseline > 0 else candidate > 0


def evaluate_group(candidate, baseline, overlap, *, tau_ns, min_samples,
                   latency_limit=1.05, cadence_limit=1.05, output_min=0.97):
    if (type(tau_ns) is not int or tau_ns <= 0
            or type(min_samples) is not int or min_samples <= 0):
        raise ValueError("invalid acceptance settings")
    if (not isfinite(latency_limit) or not isfinite(cadence_limit)
            or not isfinite(output_min) or latency_limit <= 0
            or cadence_limit <= 0 or not 0 < output_min <= 1):
        raise ValueError("invalid acceptance limits")
    reasons = []
    if not overlap.get("accepted"):
        reasons.append("overlap")
    if len(candidate) != len(baseline):
        reasons.append("trace-mismatch")
        return dict(accepted=False, reasons=reasons, metrics={})
    if len(candidate) < min_samples or len(baseline) < min_samples:
        reasons.append("sample-size")
        return dict(accepted=False, reasons=reasons, metrics={})

    candidate_metrics = [_stream_metrics(stream, tau_ns) for stream in candidate]
    baseline_metrics = [_stream_metrics(stream, tau_ns) for stream in baseline]
    latency_failed = False
    for key in ("first_content_ns", "completion_ns"):
        for fraction in (0.95, 0.99):
            observed = _percentile([row[key] for row in candidate_metrics], fraction)
            reference = _percentile([row[key] for row in baseline_metrics], fraction)
            if _over_limit(observed, reference, latency_limit):
                latency_failed = True
    if latency_failed:
        reasons.append("latency")

    cadence_failed = False
    cadence_metrics = {}
    for observed_row, reference_row in zip(candidate_metrics, baseline_metrics):
        for key in ("gap_p95_ns", "gap_p99_ns", "max_gap_ns", "stall_fraction"):
            if _over_limit(observed_row[key], reference_row[key], cadence_limit):
                cadence_failed = True
    for key in ("gap_p95_ns", "gap_p99_ns", "max_gap_ns", "stall_fraction"):
        cadence_metrics[key] = dict(
            candidate=max(row[key] for row in candidate_metrics),
            baseline=max(row[key] for row in baseline_metrics))
    if cadence_failed:
        reasons.append("cadence")

    observed_output = sum(row["output_tokens"] for row in candidate_metrics)
    reference_output = sum(row["output_tokens"] for row in baseline_metrics)
    if observed_output < reference_output * output_min:
        reasons.append("output")
    if any(stream["errors"] for stream in candidate):
        reasons.append("new-errors")
    metrics = dict(cadence=cadence_metrics, output_tokens=observed_output,
                   baseline_output_tokens=reference_output)
    return dict(accepted=not reasons, reasons=reasons, metrics=metrics)
