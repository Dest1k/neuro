# SPDX-License-Identifier: MIT
"""Offline bounds for a cumulative series. No group attribution or control."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Read:
    series: str
    generation: str
    clock: str
    start_ns: int
    end_ns: int
    count: int


def _nat(value):
    return type(value) is int and value >= 0


def publication(before, after):
    """Return delta and inclusive publication bounds, or None without evidence.

    Assumes one uninterrupted counter lifetime, fresh uncached reads and a
    value sampled somewhere inside each read. A reset hidden by subsequent
    growth cannot be detected from two values. Bind generation at the source.
    """
    for read in (before, after):
        if not isinstance(read, Read):
            return None
        if not all(isinstance(s, str) and s.strip()
                   for s in (read.series, read.generation, read.clock)):
            return None
        if not all(map(_nat, (read.start_ns, read.end_ns, read.count))):
            return None
    if (before.series, before.generation, before.clock) != (
            after.series, after.generation, after.clock):
        return None
    if not before.start_ns <= before.end_ns <= after.start_ns <= after.end_ns:
        return None
    if after.count <= before.count:
        return None
    return after.count - before.count, before.start_ns, after.end_ns


def linked_lag(before, after, *, visible_ns, clock, max_publish_ns=None):
    """Conditional lag bounds for an **independently linked** group.

    Both delivery and publication follow the engine event, in either order.
    All times must already be on the same clock. A finite ceiling requires
    a proven engine-to-publication budget, never an observed scrape period.
    Missing upper evidence is represented by (lower, None).
    """
    window = publication(before, after)
    if window is None or not _nat(visible_ns) or clock != before.clock:
        return None
    _, earliest, latest = window
    lower = max(0, visible_ns - latest)
    if max_publish_ns is None:
        return lower, None
    if not _nat(max_publish_ns):
        return None
    upper = visible_ns - max(0, earliest - max_publish_ns)
    return (lower, upper) if upper >= lower else None
