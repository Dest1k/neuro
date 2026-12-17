"""Offline NHIT1 diagnostics. Stage overlap alone cannot establish causality."""
import re

SLOW_ACK_NS = 5_000_000
STAGES = ("to_proof", "proof", "verify", "to_ledger", "ledger", "finish")


def parse_hits(output, expected):
    """Index the seven host timestamps by exact callback return within one PID."""
    # AttemptProfile::hit_limit also covers the warm-up.
    if type(expected) is not int or not 0 <= expected <= 2048:
        raise ValueError("invalid hit count")
    hits = {}
    last_done = last_finish = 0
    for line in output.splitlines():
        if b"NHIT" not in line:
            continue
        if not re.fullmatch(rb"NHIT1(?: [0-9]{1,19}){7}", line):
            raise ValueError("invalid hit timing record")
        times = list(map(int, line.split()[1:]))
        if not (last_done < times[0] and last_finish <= times[0] and times == sorted(times)
                and times[-1] < 2**63 and len(hits) < expected):
            raise ValueError("inconsistent hit timing")
        last_done, last_finish = times[0], times[-1]
        hits[last_done] = times
    if len(hits) != expected:
        raise ValueError("incomplete hit timing")
    return hits


def hit_intervals(times, entry, seen):
    """Clip the six consecutive stages to [max(entry, done), seen)."""
    done = times[0]
    start = max(entry, done)
    window = max(0, seen - start)
    stage_ns = {}
    overlap_ns = {}
    for stage, first, last in zip(STAGES, times, times[1:]):
        stage_ns[stage] = last - first
        overlap_ns[stage] = max(0, min(seen, last) - max(start, first))
    return dict(done_ns=done, window_start_ns=start, hold_seen_ns=seen,
                window_ns=window, stage_ns=stage_ns, overlap_ns=overlap_ns)


def _stage_durations(times):
    return {stage: last - first
            for stage, first, last in zip(STAGES, times, times[1:])}


def _device_profile(table):
    """Include every recorded hit once, even when no hold matched it."""
    first_done = min(table, default=None)
    first = _stage_durations(table[first_done]) if table else None
    later = [_stage_durations(times) for done, times in table.items()
             if done != first_done]
    p50 = maximum = None
    if later:
        # Nearest rank uses the lower middle sample for an even count.
        rank = (len(later) + 1) // 2
        p50, maximum = {}, {}
        for stage in STAGES:
            values = sorted(item[stage] for item in later)
            p50[stage] = values[rank - 1]
            maximum[stage] = values[-1]
    return dict(count=len(table), first_stage_ns=first, later_count=len(later),
                later_p50_ns=p50, later_max_ns=maximum)


def _summarize(epochs):
    matched = [e["matches"][0] for e in epochs if e["matched"]]
    first = sum(m["first_hit"] for m in matched)
    window = sum(m["window_ns"] for m in matched)
    overlap = {k: sum(m["overlap_ns"][k] for m in matched) for k in STAGES}
    return dict(epochs=len(epochs), slow_epochs=sum(e["slow"] for e in epochs),
                ties=sum(e["tie"] for e in epochs), matched=len(matched),
                first_hit_epochs=first, later_hit_epochs=len(matched) - first,
                unmatched=sum(e["unmatched"] for e in epochs), window_ns=window,
                overlap_ns=overlap, uncovered_ns=window - sum(overlap.values()))


def summarize_slowest(drains, hits):
    """Summarize validated TP4 drains and per-device parse_hits results.

    The worst worker is selected by the largest raw ``drained_ack_ns``. All
    workers sharing that ACK are reported, even when their PIDs differ.
    Exact nonzero ``last_done_ns`` is looked up only in the same device's
    NHIT1 table. The zero-based hit index includes warm-up records even
    when no drain observed them. Ties retain individual matches and are
    excluded from the first/later epoch counts and stage durations.
    """
    epochs = []
    for event in drains:
        entry = event["request_in_ns"]
        workers = event["workers"]
        worst_ack = max(worker["drained_ack_ns"] for worker in workers)
        worst = [worker for worker in workers
                 if worker["drained_ack_ns"] == worst_ack]
        worst.sort(key=lambda worker: (worker["device"], worker["pid"]))
        matches = []
        for worker in worst:
            done = worker["last_done_ns"]
            device_hits = hits[str(worker["device"])]
            times = device_hits.get(done)
            if done and times is not None:
                match = hit_intervals(times, entry, worker["hold_seen_ns"])
                hit_index = sum(earlier < done for earlier in device_hits)
                match.update(device=worker["device"], pid=worker["pid"],
                             hit_index=hit_index, first_hit=hit_index == 0,
                             uncovered_ns=match["window_ns"] - sum(match["overlap_ns"].values()))
                matches.append(match)
        tie = len(worst) != 1
        matched = not tie and len(matches) == 1
        unmatched = not tie and not matches
        epoch = dict(
            epoch=event["epoch"],
            request_in_ns=entry,
            ack_ns=worst_ack,
            delay_ns=worst_ack - entry,
            slow=worst_ack - entry > SLOW_ACK_NS,
            pids=[worker["pid"] for worker in worst],
            tie=tie,
            matched=matched,
            unmatched=unmatched,
            matches=matches,
        )
        if matched:
            match = matches[0]
            epoch.update(
                window_ns=match["window_ns"],
                overlap_ns=match["overlap_ns"],
                uncovered_ns=match["uncovered_ns"],
            )
        epochs.append(epoch)
    return dict(
        threshold_ns=SLOW_ACK_NS,
        stages=list(STAGES),
        epochs=epochs,
        all=_summarize(epochs),
        slow=_summarize([epoch for epoch in epochs if epoch["slow"]]),
        by_device={device: _device_profile(table) for device, table in hits.items()},
    )
