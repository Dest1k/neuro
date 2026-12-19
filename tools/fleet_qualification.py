"""Offline evidence checks for a completed TP4 bench_fleet_window capture.

The proof verdict comes from verify_fleet_window. Missing observations or
limits leave the combined verdict false. All timestamps use host monotonic ns.
"""
from bisect import bisect_left
from dataclasses import dataclass
from math import fsum

if __package__:
    from .bench_vllm_residual import request_binding, summarize_overlap
    from .fleet_geometry import FleetGeometry
    from .fleet_server_evidence import read_server_evidence
else:
    from bench_vllm_residual import request_binding, summarize_overlap
    from fleet_geometry import FleetGeometry
    from fleet_server_evidence import read_server_evidence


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
    require_request_ids: bool = False  # external policy, independent of result.json

    def __post_init__(self):
        counts = self.min_requests, self.min_intervals, self.min_drains
        bounds = self.max_drain_p99_ms, self.max_p95_ratio, self.max_p99_ratio, self.min_tok_s_ratio
        if (self.latency not in ("server_itl_ms", "sse_gap_ms")
                or type(self.require_request_ids) is not bool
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


def _union_ns(spans):
    active = end = 0
    for start, done in sorted(spans):
        active += max(0, done - max(start, end))
        end = max(end, done)
    return active


def _stream_times(row):
    begin, start, first, last, done = (row[k] for k in (
        "request_in_ns", "start_ns", "first_ns", "last_ns", "done_ns"))
    _check(all(_integer(t) for t in (begin, start, first, last, done))
           and begin <= start < first < last <= done)
    return begin, start, first, last, done


def stream_stats(requests, *, include_server_itl=True):
    """Pool tokens over the union of [entry, done), including pre-dispatch time."""
    spans, ttft, gaps, itl = [], [], [], []
    tokens = itl_streams = 0
    for row in requests:
        _check(row["ok"] is True and row.get("error") is None)
        begin, start, first, last, done = _stream_times(row)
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
        observed = row.get("server_itl_ms", []) if include_server_itl else []
        _check(isinstance(observed, list) and all(_number(v) for v in observed))
        # Buffering can shorten the client chunk span. Use the full HTTP
        # request and allow one timestamp tick for rounding the total.
        _check(fsum(observed) * 1_000_000 <= done - start + 1)
        itl.extend(observed)
        itl_streams += len(observed) == count - 1
    _check(spans)
    active = _union_ns(spans)
    return dict(ttft_ms=_distribution(ttft), sse_gap_ms=_distribution(gaps),
                server_itl_ms=_distribution(itl), server_itl_streams=itl_streams,
                active_ns=active, completion_tokens=tokens, tok_s=tokens * 1e9 / active)


def _arms(data):
    # Only groups 1 through 6 contribute to the two measured arms.
    calls = data["calls"]
    _check(isinstance(calls, list) and len(calls) == 8)
    for i, size in enumerate((1, 1, 1, 2, 1, 1, 2, 1)):
        call = calls[i]
        _check(_integer(call["index"]) and call["index"] == i
               and call["controlled"] is (4 <= i <= 6)
               and isinstance(call["batch"], list) and len(call["batch"]) == size
               and all(row["ok"] is True and row.get("error") is None for row in call["batch"]))
    return [[row for call in group for row in call["batch"]] for group in (calls[1:4], calls[4:7])]


def _positioned(rows, position):
    """Expose only the ordinal currently being checked, never a request or its ID."""
    for slot, row in enumerate(rows):
        if position is not None:
            position["slot"] = slot
        yield row
    if position is not None:
        position.pop("slot", None)


def _check_timeline(calls, *, position=None):
    """Include the warm-up and post-check when separating request groups."""
    previous_end = 0
    for group, call in enumerate(calls):
        if position is not None:
            position["group"] = group
        entries, starts, _, _, ends = zip(*(_stream_times(row) for row in
                                            _positioned(call["batch"], position)))
        # Groups may touch. Within a group the HTTP intervals must overlap,
        # even though individual dispatch times can differ.
        _check(len(set(entries)) == 1 and entries[0] >= previous_end and max(starts) < min(ends))
        previous_end = max(ends)


def _check_client_order(data):
    """Check all groups before subtracting timestamps. Does not attest clock identity."""
    try:
        _arms(data)
        calls = data["calls"]
        _check_timeline(calls)
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError("invalid fleet evidence") from exc
    drains = data.get("drains")
    _check(isinstance(drains, list) and len(drains) == 3)
    previous_epoch = 0
    for i, call in enumerate(calls):
        rows = call["batch"]
        entry = rows[0]["request_in_ns"]  # _check_timeline checks the shared entry.
        dispatch, callback = call.get("dispatch_ns"), call.get("callback_ns")
        _check(_integer(dispatch) and _integer(callback) and entry <= dispatch <= callback)
        if call["controlled"]:
            event = drains[i - 4]
            _check(isinstance(event, dict))
            epoch = event.get("epoch")
            _check(_integer(epoch) and epoch > previous_epoch)
            previous_epoch = epoch
            published = event.get("inhibit_published_ns")
            _check(_integer(event.get("request_in_ns")) and event["request_in_ns"] == entry
                   and all(_integer(row.get("epoch")) and row["epoch"] == epoch for row in rows)
                   and _integer(published) and entry <= published <= dispatch)
            if "publish_start_ns" in event:
                begin = event["publish_start_ns"]
                _check(_integer(begin) and entry <= begin <= published)
        for row in rows:
            start, post_begin, post_return, first = (row.get(k) for k in (
                "start_ns", "post_begin_ns", "post_return_ns", "first_ns"))
            _check(all(_integer(t) for t in (start, post_begin, post_return, first))
                   and callback <= start <= post_begin <= post_return <= first)


def client_intervals(data):
    """Split entry-to-first time into integer ns for measured groups 1–6.

    Validate all eight groups. Reject incomplete timing data with ValueError.
    This diagnostic neither waits for worker ACKs nor qualifies a window.
    """
    _check_client_order(data)
    groups = []
    for i, call in enumerate(data["calls"]):
        rows = call["batch"]
        entry = rows[0]["request_in_ns"]
        dispatch, callback = call["dispatch_ns"], call["callback_ns"]
        streams = []
        for row in rows:
            start, post_begin, post_return, first = (row[k] for k in (
                "start_ns", "post_begin_ns", "post_return_ns", "first_ns"))
            streams.append(dict(
                callback_to_start_ns=start - callback,
                start_to_post_ns=post_begin - start,
                post_call_ns=post_return - post_begin,
                return_to_first_ns=first - post_return))
        if 1 <= i <= 6:
            groups.append(dict(index=i, controlled=call["controlled"],
                               entry_to_dispatch_ns=dispatch - entry,
                               dispatch_to_callback_ns=callback - dispatch,
                               streams=streams))
    return groups


def hold_to_client(data):
    """Split controlled-group delays in ns from the end of hold publication.

    The reference is inhibit_published_ns, after send returns. Neither the
    earlier trace timestamp nor a worker acknowledgement marks this boundary.
    """
    intervals = client_intervals(data)
    groups = []
    for group, event in zip(intervals[3:], data["drains"], strict=True):
        call = data["calls"][group["index"]]
        entry = event["request_in_ns"]
        begin, published = event.get("publish_start_ns"), event["inhibit_published_ns"]
        # client_intervals checks ordering when present. This split requires it.
        _check(_integer(begin))
        streams = []
        for row, timing in zip(call["batch"], group["streams"], strict=True):
            start, first = row["start_ns"], row["first_ns"]
            streams.append(dict(
                callback_to_start_ns=timing["callback_to_start_ns"],
                published_to_start_ns=start - published,
                start_to_first_ns=first - start,
                entry_to_first_ns=first - entry))
        groups.append(dict(
            index=group["index"], epoch=event["epoch"],
            entry_to_publish_ns=begin - entry,
            publish_ns=published - begin,
            published_to_dispatch_ns=call["dispatch_ns"] - published,
            dispatch_to_callback_ns=group["dispatch_to_callback_ns"],
            published_to_earliest_start_ns=min(s["published_to_start_ns"] for s in streams),
            streams=streams))
    return groups


def _continues_idle(previous, admitted, done):
    """Check one synchronous worker's last attempt against its previous recovery."""
    if previous is None:
        return True
    end, first_admit, first_done, idle_done = previous
    if done < idle_done:
        return False
    if done > idle_done:
        # A newer attempt must start after the previous compute has returned.
        return admitted >= idle_done
    if admitted == idle_done:
        # Admission, submission and completion may share a single clock tick.
        return True
    if first_done == idle_done:
        # No later work. The worker reports the original admission again.
        return admitted == first_admit
    # The first resume was during decode. Only the raw idle NRESUME1
    # identifies its exact admission, but neither earlier bound may be crossed.
    return admitted >= max(end, first_done)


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
    last_idle = {}
    for event in events:
        epoch = event["epoch"]
        _check(_integer(epoch) and epoch > previous)
        previous = epoch
        group = expected.pop(epoch)
        end = event["request_end_ns"]
        _check(_integer(end) and end >= max(r["done_ns"] for r in group))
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
                   and start <= seen <= drained and done <= seen
                   and (admitted == submit == done == 0 or 0 < admitted <= submit <= done)
                   and _continues_idle(last_idle.get(pid), admitted, done))
            grant, returned, launched, resumed, idle = (ack[k] for k in (
                "resume_grant_ns", "resume_publish_end_ns", "resume_first_admitted_ns",
                "resume_first_done_ns", "idle_first_done_ns"))
            _check(all(_integer(t) for t in (grant, returned, launched, resumed, idle))
                   and drained <= grant <= returned and grant <= launched <= resumed <= idle
                   and resumed > done and idle >= end
                   and grant >= (max(r["first_ns"] for r in group) if data["decode"] else end)
                   and (resumed < idle or grant >= end))
            last_idle[pid] = end, launched, resumed, idle
            _check(all(_integer(ack[k]) and ack[k] == 0 for k in (
                "admissions_after_hold", "activity_after_drain", "cuda_errors")))
        delays.append((max(a["drained_ack_ns"] for a in acks) - arrival) / 1e6)
        publication.append((published - arrival) / 1e6)
        seen_all.append((max(a["hold_seen_ns"] for a in acks) - arrival) / 1e6)
        work_tail.append(max(0, max(a["last_done_ns"] for a in acks) - arrival) / 1e6)
        previous_start = max(a["idle_first_done_ns"] for a in acks)
        recovery.append((previous_start - end) / 1e6)
    return dict(drain_ms=_distribution(delays), publish_ms=_distribution(publication),
                hold_seen_ms=_distribution(seen_all), work_tail_ms=_distribution(work_tail),
                idle_recovery_ms=_distribution(recovery))


def done_to_idle(data):
    """Split the client's [DONE]-to-idle delay into integer nanoseconds.

    The last [DONE] in the batch can precede HTTP EOF. During decode the
    first resumed attempt can finish before the first full idle attempt.
    """
    try:
        _, controlled = _arms(data)
        _check_timeline(data["calls"])
        _check(type(data["decode"]) is bool and isinstance(data["devices"], list))
        _drains(data, controlled)
        calls, drains = data["calls"], data["drains"]
        _check(len(drains) == 3)
        groups = []
        for i, call in enumerate(calls[4:7], 4):
            rows = call["batch"]
            event = drains[i - 4]
            epoch = event["epoch"]
            _check(all(row["request_in_ns"] == event["request_in_ns"] and row["epoch"] == epoch
                       for row in rows))
            sequences = event["sequences"]
            _check(isinstance(sequences, dict) and sequences.keys() == data["workers"].keys()
                   and all(_integer(v) for v in sequences.values()))
            done = max(row["done_ns"] for row in rows)
            end = event["request_end_ns"]
            next_entry = calls[i + 1]["batch"][0]["request_in_ns"]
            # _drains binds four distinct workers by PID and checks done <= end <= idle.
            acks = {ack["device"]: ack for ack in event["workers"]}
            workers = []
            for device in data["devices"]:
                ack = acks[device]
                idle = ack["idle_first_done_ns"]
                _check(idle <= next_entry)
                if ack["resume_grant_ns"] >= end:
                    _check(ack["resume_first_done_ns"] == idle)
                workers.append(dict(device=device, end_to_idle_ns=idle - end,
                                    done_to_idle_ns=idle - done))
            groups.append(dict(index=call["index"], epoch=epoch,
                               done_to_end_ns=end - done,
                               done_to_all_idle_ns=max(w["done_to_idle_ns"] for w in workers),
                               workers=workers))
        return groups
    except (KeyError, TypeError, IndexError, AttributeError, OverflowError) as exc:
        raise ValueError("invalid fleet evidence") from exc


_PERMIT_TTL_NS = 350_000_000


def _decode_ranges(frames, index, key, resumes, first, last):
    """Return each continuous resumed period and its per-duty publications."""
    since = expires = None
    grants = {}
    for frame in frames:
        start = frame["start_ns"]
        if start < first:
            continue
        if start >= last:
            break
        duty = frame["duty"][index]
        _check(_integer(duty) and (duty == 0 or duty < 1000 and frame["reason"] == "decode"))
        if since is not None and (not duty or start >= expires):
            yield since, min(expires, start), grants
            since = None
            grants = {}
        if not duty:
            continue
        seq = frame["sequences"][key]
        if seq in resumes:
            admitted, done = resumes[seq]
            _check(_integer(admitted) and _integer(done) and start <= admitted <= done and since is None)
            since = max(done, frame["end_ns"])
        if since is not None:
            grants.setdefault(duty, []).append((start, seq))
        # A missing renewal cannot make the NIF1 grant last indefinitely.
        expires = start + _PERMIT_TTL_NS
    if since is not None:
        yield since, min(expires, last), grants


def _decode_brackets(progress, begin, end, grants):
    """Match adjacent samples to a possible sequence of worker observations."""
    earliest = (0, 0)
    previous = None
    for i in range(bisect_left(progress, (begin,)), bisect_left(progress, (end,))):
        stamp, tiles, duty = progress[i]
        if duty == 0:
            # A paused issuer needs another NRESUME1 before earning credit.
            return
        # A completed write does not prove the worker has read the renewal.
        # Match the earliest live publication consistent with all prior
        # observations. Sequence breaks ties when two writes share a tick.
        choices = grants.get(duty, ())
        lower = max(earliest, (stamp - _PERMIT_TTL_NS + 1, 0))
        pos = bisect_left(choices, lower)
        if pos == len(choices) or choices[pos][0] > stamp:
            previous = None  # Never bridge a missing or contradictory sample.
            continue
        earliest = choices[pos]
        if previous is not None:
            start, before = previous
            if tiles > before and 0 < stamp - start <= 200_000_000:
                yield start, stamp, tiles - before
        previous = stamp, tiles


def _check_receipt_times(data, evidence):
    """Bound frame reception by the calls bracketing the local peers."""
    calls = data["calls"]
    # Both baseline clients finish before peer setup. Teardown can still
    # deliver queued submissions up to the post-check. Allow clock ties.
    lower = max(row["done_ns"] for row in calls[3]["batch"])
    upper = calls[7]["batch"][0]["request_in_ns"]
    _check(set(evidence) == set(data["workers"]))
    for receipts, _, _, _ in evidence.values():
        _check(all(_integer(stamp) and lower <= stamp <= upper and type(valid) is bool
                   for stamp, valid in receipts))


def _check_progress(data, controlled, evidence):
    """Check raw samples even when no work during decode is requested."""
    _check(set(evidence) == set(data["workers"]))
    size = FleetGeometry.from_manifest(data).tiles_per_attempt
    groups = {}
    for request in controlled:
        epoch = request["epoch"]
        _check(_integer(epoch) and epoch > 0)
        groups.setdefault(epoch, []).append(request)
    arrivals = [(min(r["start_ns"] for r in group), max(r["first_ns"] for r in group))
                for group in groups.values()]
    for device in data["devices"]:
        key = str(device)
        worker = data["workers"][key]
        receipts, progress, _, holds = evidence[key]
        counters = worker["counters"]
        _check(isinstance(counters, (list, tuple)) and len(counters) in (3, 9)
               and all(_integer(n) for n in counters))
        jobs, attempts, final = counters[:3]
        # Each attempt can produce at most one receipt on this worker.
        # Count arrivals even if the independent proof check failed.
        _check(jobs == 1 and attempts > 0 and final == attempts * size and len(receipts) <= attempts)
        if len(counters) == 9:
            _check(counters[3] == counters[4] == counters[5] == len(receipts) and not any(counters[6:]))
        _check(all(_integer(n) and n <= final and n % size == 0 for _, n, _ in progress))
        # Replay coverage for every stream and worker, including devices
        # which did not happen to submit a proof during the window.
        for request in controlled:
            stats = summarize_overlap(request, ((t, device, n, d) for t, n, d in progress), [device])
            row = stats["per_device"][key]
            _check(stats["ok"] and row["coverage"] >= .75
                   and not row["duty_lost_fraction"] and not row["duty_ungated_fraction"])
        # Match summarize_arrival. A sample at dispatch may predate the hold.
        # The hold extends through the last stream's first token.
        for start, last_first in arrivals:
            stats = summarize_overlap(
                dict(first_ns=start, last_ns=last_first),
                ((t, device, n, d) for t, n, d in progress if t > start), [device])
            row = stats["per_device"][key]
            _check(stats["ok"] and row["coverage"] >= .75
                   and row["duty_zero_fraction"] == 1 and row["delta_tiles"] == 0)
        # Check the whole pause, including any renewed zeros, the tail
        # after DONE, and a second inhibition after a partial decode grant.
        starts = set()
        for start, end in holds:
            _check(_integer(start) and _integer(end) and start <= end)
            starts.add(start)
            held = progress[bisect_left(progress, (start,)):bisect_left(progress, (end,))]
            _check(all(d == 0 and n == held[0][1] for _, n, d in held))
            if not data["decode"]:
                _check(len(held) >= 2)
        for event in data["drains"]:
            ack = next(a for a in event["workers"] if a["device"] == device)
            start = ack["drained_ack_ns"]
            _check(start in starts)
            if data["decode"]:
                _check(all(0 <= duty < 1000 for t, _, duty in progress
                           if start <= t < event["request_end_ns"]))


def _decode_overlap(data, controlled, verified, evidence, *, server=None):
    """Count only independently verified arrivals bracketed by same-GPU progress.

    Every interval lies inside continuous partial grants and a real payload span.
    A receipt can still describe an earlier attempt. The wire format does not
    bind the proof to an admission, so never report an exact causal match.
    """
    _check(data["first_token_events"] is True)
    size = FleetGeometry.from_manifest(data).tiles_per_attempt

    def end_of_decode(row):
        if server is None:
            return row["last_ns"]
        return min(row["last_ns"], server[row["request_id"]][1])

    # The first commit precedes the first payload on every stream. At the
    # last first payload, only streams still generating can supply overlap.
    # A slow client draining buffered output cannot extend a server window.
    spans = [(r["first_ns"], end_of_decode(r)) for r in controlled
             if r["first_ns"] < end_of_decode(r)]
    windows = []
    for call in data["calls"]:
        if call["controlled"]:
            begin = max(r["first_ns"] for r in call["batch"])
            end = max(end_of_decode(r) for r in call["batch"])
            if begin < end:
                windows.append((begin, end))
    by_device = {}
    observed = 0
    for i, device in enumerate(data["devices"]):
        key = str(device)
        receipts, progress, resumes, _ = evidence[key]
        stamps = [stamp for stamp, valid in receipts if valid is True]
        _check(len(stamps) == len(receipts) == verified["per_device"][key]["verified"]
               and all(_integer(t) for t in stamps) and stamps == sorted(stamps))
        observed += len(stamps)
        worker = data["workers"][key]
        _check(stamps == [entry[0] for entry in worker["receipts"]])
        matches = attempts = 0
        for first, last in windows:
            for begin, end, grants in _decode_ranges(data["frames"], i, key, resumes, first, last):
                for a, b, delta in _decode_brackets(progress, begin, end, grants):
                    attempts += delta // size
                    # Half-open brackets count a receipt at a shared boundary once.
                    matches += bisect_left(stamps, b) - bisect_left(stamps, a)
        by_device[key] = dict(sampled_attempts=attempts, verified_with_progress=matches)
    total = sum(v["verified_with_progress"] for v in by_device.values())
    _check(total <= observed == verified["verified"])
    return dict(payload_ns=_union_ns(spans), per_device=by_device, verified_with_progress=total,
                proof_attempt_linked=False)


def qualify_window(data, verified, *, limits=None, worker_evidence=None, server_evidence=None):
    """Keep proof success separate from qualification. No implicit SLO.

    verify_window passes per-device receipts, progress, resumes and holds
    after checking proofs and replaying drain events. Both modes require samples.
    Only decode trials must also establish useful work during generation.
    """
    proof = (isinstance(verified, dict) and verified.get("ok") is True
             and _integer(verified.get("receipts")) and verified["receipts"] > 0
             and _integer(verified.get("verified")) and verified["verified"] == verified["receipts"]
             and _integer(verified.get("duplicate_roots")) and verified["duplicate_roots"] == 0)
    decode = data.get("decode") if isinstance(data, dict) else None
    # The legacy scope can be set before the timeline check. Record the reader's
    # actual control flow independently, without a second read or a new fallback.
    diagnostics = dict(server_supplied=server_evidence is not None, server_reader="not_called")
    verdict = dict(qualified=False, proof_ok=proof, measurement_valid=False, drain_ok=False,
                   qualification_diagnostics=diagnostics,
                   inference_slo_ok=False, sample_sufficient=False,
                   request_binding="invalid", qualification_scope="invalid_binding",
                   decode=decode if type(decode) is bool else None,
                   decode_overlap_ok=None if decode is False else False, decode_overlap=None)
    invalid = (KeyError, TypeError, ValueError, IndexError, AttributeError, OverflowError)
    try:
        baseline, controlled = _arms(data)
    except invalid:
        diagnostics["client_failure"] = dict(stage="call_shape")
        return verdict
    # Invalid token times must not erase the independent drain replay.
    try:
        events = _drains(data, controlled)
        drain = events["drain_ms"]
        verdict.update(events, drain_ok=not isinstance(limits, Limits) or drain["p99"] <= limits.max_drain_p99_ms)
    except invalid:
        drain = _distribution([])
    position = dict(stage="binding")
    try:
        binding = request_binding(data["calls"])
        verdict["request_binding"] = binding
        required = isinstance(limits, Limits) and limits.require_request_ids
        inline = binding == "untracked" and not required and server_evidence is None
        if binding == "client_echo":
            verdict["qualification_scope"] = "server_evidence_missing"
        elif binding == "untracked":
            verdict["qualification_scope"] = "request_ids_missing" if not inline else "reported_metrics_only"
        position = dict(stage="timeline")
        _check_timeline(data["calls"], position=position)
        position = dict(stage="baseline")
        a = stream_stats(_positioned(baseline, position), include_server_itl=inline)
        position = dict(stage="controlled")
        b = stream_stats(_positioned(controlled, position), include_server_itl=inline)
        position = dict(stage="measurement")
        verdict.update(baseline=a, controlled=b)
        verdict["measurement_valid"] = (
            binding != "invalid" and data.get("finished") is True
            and data.get("measurement_valid") is True and bool(data["workers"])
            and all(_integer(w["exit"]) and w["exit"] == 0 and w["error"] is None
                    for w in data["workers"].values()))
    except invalid:
        # _arms validated the group sizes. Convert a flattened arm ordinal back
        # to its call and slot only on failure. Cross-row failures have no slot.
        if position["stage"] in ("baseline", "controlled") and "slot" in position:
            first = 1 if position["stage"] == "baseline" else 4
            slot = position.pop("slot")
            for group in range(first, first + 3):
                size = len(data["calls"][group]["batch"])
                if slot < size:
                    position.update(group=group, slot=slot)
                    break
                slot -= size
        diagnostics["client_failure"] = position
        return verdict
    if verdict["measurement_valid"]:
        try:
            # Receipt bounds rely on the call timeline, even when the
            # independent drain replay could not reconstruct the holds.
            if data.get("drain_events") is True and len(data["devices"]) == 4:
                _check_receipt_times(data, worker_evidence)
            if drain["n"]:
                _check_progress(data, controlled, worker_evidence)
        except invalid:
            verdict["measurement_valid"] = False
    if decode is True and proof and drain["n"] and verdict["measurement_valid"]:
        try:
            overlap = _decode_overlap(data, controlled, verified, worker_evidence)
            verdict.update(decode_overlap=overlap, decode_overlap_ok=overlap["verified_with_progress"] > 0)
        except invalid:
            pass
    if not isinstance(limits, Limits):
        return verdict
    latency = limits.latency
    verdict["latency"] = latency
    if inline:
        errors = data.get("inference_errors")
    else:
        # Preserve proof, drain and client diagnostics on a missing or invalid
        # external record. Never fall back to inline data or client chunk gaps.
        if decode is True:
            verdict["client_decode_overlap"] = verdict["decode_overlap"]
            verdict.update(decode_overlap=None, decode_overlap_ok=False)
        if binding != "client_echo" or server_evidence is None:
            return verdict
        if not required or latency != "server_itl_ms":
            verdict["qualification_scope"] = "server_policy_required"
            return verdict
        try:
            diagnostics["server_reader"] = "called"
            server, errors = read_server_evidence(data, server_evidence)
            diagnostics["server_reader"] = "returned"

            def correlated(rows):
                return stream_stats(dict(row, server_itl_ms=server[row["request_id"]][0])
                                    for row in rows)

            a, b = correlated(baseline), correlated(controlled)
            if decode is True and verdict.get("client_decode_overlap") is not None:
                overlap = _decode_overlap(data, controlled, verified, worker_evidence, server=server)
                verdict.update(decode_overlap=overlap,
                               decode_overlap_ok=overlap["verified_with_progress"] > 0)
        except invalid:
            if diagnostics["server_reader"] == "called":
                diagnostics["server_reader"] = "rejected"
            verdict["qualification_scope"] = "server_evidence_invalid"
            return verdict
        verdict.update(baseline=a, controlled=b, qualification_scope="verified_server_events")
    comparable = latency != "server_itl_ms" or all(
        arm["server_itl_streams"] == arm["ttft_ms"]["n"] for arm in (a, b))
    verdict["sample_sufficient"] = comparable and drain["n"] >= limits.min_drains and all(
        arm["ttft_ms"]["n"] >= limits.min_requests and arm[latency]["n"] >= limits.min_intervals
        for arm in (a, b))
    verdict["inference_slo_ok"] = (
        comparable and isinstance(errors, dict)
        and all(_integer(errors.get(k)) and errors[k] == 0 for k in ("errors", "oom", "preemptions"))
        and b["tok_s"] >= a["tok_s"] * limits.min_tok_s_ratio
        and all(a[key][p] is not None and b[key][p] is not None
                and b[key][p] <= a[key][p] * ratio for key in ("ttft_ms", latency)
                for p, ratio in (("p95", limits.max_p95_ratio), ("p99", limits.max_p99_ratio))))
    verdict["qualified"] = (decode is False or verdict["decode_overlap_ok"] is True) and all(verdict[k] for k in (
        "proof_ok", "measurement_valid", "drain_ok", "inference_slo_ok", "sample_sufficient"))
    return verdict
