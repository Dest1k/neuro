"""Descriptive stream cadence and exact prefix deficit on one clock."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Release:
    attempt: str
    sequence: int
    time_ns: int
    amount: int  # New finalized/usage tokens OR visible characters, never both.


def describe(releases, *, attempt, source, start_ns, end_ns, expected_events,
             expected_amount, stall_ns):
    """Retain gaps between positive releases. Zero-size events do not end stalls.

    Supply a separate closed count and total to detect truncation. Collect
    engine groups, client usage increments and client text independently under the same
    opaque key. No clock conversion and no interpolation of group timestamps.
    """
    def uint(v):
        return type(v) is int and 0 <= v < 2**63

    if (source not in ("engine_groups", "usage_tokens", "visible_text") or not isinstance(attempt, str)
            or not attempt or not all(uint(v) for v in (
                start_ns, end_ns, expected_events, expected_amount, stall_ns))
            or end_ns <= start_ns or not expected_events or not expected_amount or not stall_ns):
        raise ValueError("invalid series metadata")
    previous = start_ns
    times, sizes = [], []
    count = 0
    for event in releases:
        if (not isinstance(event, Release) or event.attempt != attempt
                or not all(uint(v) for v in (event.sequence, event.amount, event.time_ns))
                or event.sequence != count or count >= expected_events
                or not previous <= event.time_ns <= end_ns):
            raise ValueError("discontinuous or invalid release series")
        count += 1
        previous = event.time_ns
        if event.amount:
            times.append(previous)
            sizes.append(event.amount)
    if count != expected_events or sum(sizes) != expected_amount:
        raise ValueError("incomplete series")
    gaps = [b-a for a, b in zip(times, times[1:])]
    ordered = sorted(gaps)

    def percentile(p):
        return ordered[(len(ordered) * p - 1) // 100] if ordered else None

    span = times[-1] - times[0]
    excess = sum(max(0, duration - stall_ns) for duration in gaps)
    full_stalls = [times[0] - start_ns, *gaps, end_ns - times[-1]]
    horizon = end_ns - start_ns
    deficit = expected_amount * horizon - sum(
        amount * (end_ns - stamp) for stamp, amount in zip(times, sizes)
    )
    return dict(source=source, unit="characters" if source == "visible_text" else "tokens",
                event_count=count, empty_events=count-len(times), releases=len(times),
                release_sizes=sizes, time_to_first_ns=times[0]-start_ns,
                tail_ns=end_ns-times[-1], span_ns=span, gaps_ns=gaps,
                p50_ns=percentile(50), p95_ns=percentile(95), p99_ns=percentile(99),
                max_ns=max(gaps, default=None), max_stall_ns=max(full_stalls),
                stall_threshold_ns=stall_ns,
                stalls=sum(d > stall_ns for d in gaps), excess_ns=excess,
                excess_fraction=excess/span if span else None,
                prefix_deficit_amount_ns=deficit,
                prefix_deficit_fraction=deficit / (expected_amount * horizon))
