"""Offline evidence checks for a completed TP4 bench_fleet_window capture.

The proof verdict comes from verify_fleet_window. Missing observations or
limits leave the combined verdict false. All timestamps use host monotonic ns.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Limits:
    """Choose these before the trial. Counts apply separately to both arms."""
    min_requests: int
    min_intervals: int
    min_drains: int
    max_drain_p99_ms: float
    max_p95_ratio: float
    max_p99_ratio: float
    min_tok_s_ratio: float
    latency: str  # explicit server_itl_ms or sse_gap_ms

    def __post_init__(self):
        counts = self.min_requests, self.min_intervals, self.min_drains
        bounds = self.max_drain_p99_ms, self.max_p95_ratio, self.max_p99_ratio, self.min_tok_s_ratio
        if (self.latency not in ("server_itl_ms", "sse_gap_ms")
                or not all(_integer(v) and v > 0 for v in counts)
                or not all(_number(v) and v > 0 for v in bounds)):
            raise ValueError("invalid trial limits")


def _integer(x):
    return type(x) is int and 0 <= x < 2**63


def _number(x):
    return type(x) in (float, int) and 0 <= x < 2**63


def _check(condition):
    if not condition:
        raise ValueError("invalid fleet evidence")


def _distribution(values):
    """Nearest ranks. Adjacent ranks show sensitivity, not a confidence interval."""
    if not values:
        return dict(n=0, p95=None, p99=None, max=None, p99_neighbors=None)
    sample = sorted(values)
    n = len(sample)
    tail = (99 * n - 1) // 100
    return dict(n=n, p95=sample[(95 * n - 1) // 100], p99=sample[tail], max=sample[-1],
                p99_neighbors=[sample[max(0, tail - 1)], sample[min(n - 1, tail + 1)]])


def stream_stats(requests):
    """Pool tokens over the union of [entry, done), including pre-dispatch time."""
    spans, ttft, gaps, itl = [], [], [], []
    tokens = itl_streams = 0
    for row in requests:
        _check(row["ok"] is True and row.get("error") is None)
        begin, start, first, last, done = (row[k] for k in (
            "request_in_ns", "start_ns", "first_ns", "last_ns", "done_ns"))
        _check(all(_integer(t) for t in (begin, start, first, last, done))
               and begin <= start < first < last <= done)
        count = row["completion_tokens"]
        _check(_integer(count) and count > 1)
        tokens += count
        spans.append((begin, done))
        ttft.append((first - begin) / 1e6)
        chunks = row["chunk_ns"]
        _check(isinstance(chunks, list) and chunks and all(_integer(t) for t in chunks)
               and chunks[0] == first and chunks[-1] == last
               and _integer(row["chunks"]) and row["chunks"] == len(chunks))
        for a, b in zip(chunks, chunks[1:]):
            _check(a <= b)
            gaps.append((b - a) / 1e6)
        # A scrape average, percentile or itl_est_ms cannot supply these samples.
        observed = row.get("server_itl_ms", [])
        _check(isinstance(observed, list) and all(_number(v) for v in observed))
        itl.extend(observed)
        itl_streams += len(observed) == count - 1
    _check(spans)
    active = end = 0
    for start, done in sorted(spans):
        active += max(0, done - max(start, end))
        end = max(end, done)
    return dict(ttft_ms=_distribution(ttft), sse_gap_ms=_distribution(gaps),
                server_itl_ms=_distribution(itl), server_itl_streams=itl_streams,
                active_ns=active, completion_tokens=tokens, tok_s=tokens * 1e9 / active)


def _arms(data):
    # The current harness includes a warm-up (0) and post-check (7).
    calls = data["calls"]
    _check(isinstance(calls, list) and len(calls) == 8)
    previous_end = 0
    for i, size in enumerate((1, 1, 1, 2, 1, 1, 2, 1)):
        call = calls[i]
        _check(_integer(call["index"]) and call["index"] == i
               and call["controlled"] is (4 <= i <= 6)
               and isinstance(call["batch"], list) and len(call["batch"]) == size
               and all(row["ok"] is True and row.get("error") is None for row in call["batch"]))
        if 1 <= i <= 6:
            _check(min(row["request_in_ns"] for row in call["batch"]) >= previous_end)
            previous_end = max(row["done_ns"] for row in call["batch"])
    return [[row for call in group for row in call["batch"]] for group in (calls[1:4], calls[4:7])]


def _drains(data, controlled):
    """Match every inhibition to its requests and every GPU to its live PID."""
    _check(data.get("drain_events") is True and "drain_error" not in data)
    devices = data["devices"]
    _check(len(devices) == 4 and all(_integer(d) for d in devices) and len(set(devices)) == 4)
    workers = data["workers"]
    _check(set(workers) == set(map(str, devices)))
    pids = {d: workers[str(d)]["pid"] for d in devices}
    _check(all(_integer(p) and p > 0 for p in pids.values()) and len(set(pids.values())) == 4)
    expected = {}
    for row in controlled:
        epoch = row["epoch"]
        _check(_integer(epoch) and epoch > 0)
        expected.setdefault(epoch, []).append(row)
    events = data["drains"]
    _check(isinstance(events, list) and len(events) == len(expected))
    delays, publication, seen_all, work_tail, recovery = [], [], [], [], []
    previous = previous_start = 0
    sequences = {d: 0 for d in devices}
    for event in events:
        epoch = event["epoch"]
        _check(_integer(epoch) and epoch > previous)
        previous = epoch
        group = expected.pop(epoch)
        arrival, published = event["request_in_ns"], event["inhibit_published_ns"]
        start = event.get("publish_start_ns", published)
        _check(_integer(arrival) and _integer(published) and _integer(start) and arrival <= start <= published
               and all(r["request_in_ns"] == arrival for r in group)
               and previous_start <= arrival <= published <= min(r["start_ns"] for r in group))
        previous_start = published
        acks = event["workers"]
        _check(isinstance(acks, list) and len(acks) == len(devices))
        pending = pids.copy()
        for ack in acks:
            d, pid = ack["device"], ack["pid"]
            _check(_integer(d) and _integer(pid) and pending.pop(d) == pid
                   and _integer(ack["epoch"]) and ack["epoch"] == epoch)
            seq = ack["sequence"]
            _check(_integer(seq) and seq > sequences[d] and seq == event["sequences"][str(d)])
            sequences[d] = seq
            seen, admitted, submit, done, drained = (ack[k] for k in (
                "hold_seen_ns", "last_admitted_ns", "last_submit_ns", "last_done_ns", "drained_ack_ns"))
            _check(all(_integer(t) for t in (seen, admitted, submit, done, drained))
                   and start <= seen <= drained and admitted <= seen
                   and (admitted == submit == done == 0 or 0 < admitted <= submit <= done <= drained))
            grant, returned, launched, resumed, idle = (ack[k] for k in (
                "resume_grant_ns", "resume_publish_end_ns", "resume_first_admitted_ns",
                "resume_first_done_ns", "idle_first_done_ns"))
            _check(all(_integer(t) for t in (grant, returned, launched, resumed, idle))
                   and drained <= grant <= returned and grant <= launched <= resumed <= idle)
            _check(all(_integer(ack[k]) and ack[k] == 0 for k in (
                "admissions_after_hold", "activity_after_drain", "cuda_errors")))
        delays.append((max(a["drained_ack_ns"] for a in acks) - arrival) / 1e6)
        publication.append((published - arrival) / 1e6)
        seen_all.append((max(a["hold_seen_ns"] for a in acks) - arrival) / 1e6)
        work_tail.append(max(0, max(a["last_done_ns"] for a in acks) - arrival) / 1e6)
        end = event["request_end_ns"]
        _check(_integer(end) and end >= max(r["done_ns"] for r in group)
               and all(a["idle_first_done_ns"] >= end for a in acks))
        previous_start = max(a["idle_first_done_ns"] for a in acks)
        recovery.append((previous_start - end) / 1e6)
    return dict(drain_ms=_distribution(delays), publish_ms=_distribution(publication),
                hold_seen_ms=_distribution(seen_all), work_tail_ms=_distribution(work_tail),
                idle_recovery_ms=_distribution(recovery))


def qualify_window(data, verified, *, limits=None):
    """Keep legacy proof success separate from qualification. No implicit SLO."""
    proof = (isinstance(verified, dict) and verified.get("ok") is True
             and _integer(verified.get("receipts")) and verified["receipts"] > 0
             and _integer(verified.get("verified")) and verified["verified"] == verified["receipts"]
             and _integer(verified.get("duplicate_roots")) and verified["duplicate_roots"] == 0)
    verdict = dict(qualified=False, proof_ok=proof, measurement_valid=False, drain_ok=False,
                   inference_slo_ok=False, sample_sufficient=False)
    invalid = (KeyError, TypeError, ValueError, IndexError, AttributeError)
    try:
        baseline, controlled = _arms(data)
        a, b = stream_stats(baseline), stream_stats(controlled)
        verdict.update(baseline=a, controlled=b)
        verdict["measurement_valid"] = (
            data.get("finished") is True and data.get("measurement_valid") is True and bool(data["workers"])
            and all(_integer(w["exit"]) and w["exit"] == 0 and w["error"] is None
                    for w in data["workers"].values()))
    except invalid:
        return verdict
    try:
        events = _drains(data, controlled)
        drain = events["drain_ms"]
        verdict.update(events, drain_ok=True)
    except invalid:
        drain = _distribution([])
    if not isinstance(limits, Limits):
        return verdict
    latency = limits.latency
    verdict["latency"] = latency
    verdict["drain_ok"] = verdict["drain_ok"] and drain["p99"] <= limits.max_drain_p99_ms
    verdict["sample_sufficient"] = drain["n"] >= limits.min_drains and all(
        arm["ttft_ms"]["n"] >= limits.min_requests and arm[latency]["n"] >= limits.min_intervals
        and (latency != "server_itl_ms" or arm["server_itl_streams"] == arm["ttft_ms"]["n"])
        for arm in (a, b))
    errors = data.get("inference_errors")
    verdict["inference_slo_ok"] = (
        isinstance(errors, dict)
        and all(_integer(errors.get(k)) and errors[k] == 0 for k in ("errors", "oom", "preemptions"))
        and b["tok_s"] >= a["tok_s"] * limits.min_tok_s_ratio
        and all(a[key][p] is not None and b[key][p] is not None
                and b[key][p] <= a[key][p] * ratio for key in ("ttft_ms", latency)
                for p, ratio in (("p95", limits.max_p95_ratio), ("p99", limits.max_p99_ratio))))
    verdict["qualified"] = all(verdict[k] for k in (
        "proof_ok", "measurement_valid", "drain_ok", "inference_slo_ok", "sample_sufficient"))
    return verdict
