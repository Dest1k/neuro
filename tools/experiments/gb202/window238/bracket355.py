# SPDX-License-Identifier: MIT
"""Offline index over one immutable batch of validated progress and receipt rows."""
from bisect import bisect_left, bisect_right

MAX_GAP = 200_000_000


class Rank:
    def __init__(self, events, rows):
        # verify_window supplies monotone timestamps. Standalone callers may not.
        self.all_times = sorted(t for t, _ in events)
        self.valid = valid = sorted(t for t, ok in events if ok)
        self.stamps = stamps = []
        self.edges = edges = bytearray()
        self.eligible = eligible = [0]
        self.covered = covered = []
        cursor = 0
        for stamp, tiles, _ in rows:
            if stamps:
                start = stamps[-1]
                if stamp <= start or tiles < previous:
                    raise ValueError("non-monotonic progress")
                short = stamp - start <= MAX_GAP
                eligible.append(eligible[-1] + short)
                growing = short and tiles > previous
                edges.append(growing)
                if growing:
                    # Each occurrence is consumed once, even at a shared endpoint.
                    while cursor < len(valid) and valid[cursor] <= stamp:
                        if valid[cursor] >= start:
                            covered.append(valid[cursor])
                        cursor += 1
            stamps.append(stamp)
            previous = tiles

    def count(self, first, last):
        def occurrences(stamps):
            return max(0, bisect_right(stamps, last) - bisect_left(stamps, first))

        lo = bisect_left(self.stamps, first)
        hi = bisect_right(self.stamps, last) - 1
        matches = None
        if lo < hi and self.eligible[hi] > self.eligible[lo]:
            # A global match at an endpoint might rely solely on an outside edge.
            left = bisect_left if self.edges[lo] else bisect_right
            right = bisect_right if self.edges[hi-1] else bisect_left
            matches = right(self.covered, self.stamps[hi]) - left(self.covered, self.stamps[lo])
        return dict(receipts=occurrences(self.all_times), verified=occurrences(self.valid),
                    with_progress=matches)


class Index:
    def __init__(self, receipts, progress):
        self.ranks = {gpu: Rank(events, progress[gpu]) for gpu, events in receipts.items()}

    def count(self, first=0, last=2**63-1):
        devices = {gpu: rank.count(first, last) for gpu, rank in self.ranks.items()}
        totals = {key: sum(row[key] for row in devices.values()) for key in ("receipts", "verified")}
        known = [row["with_progress"] for row in devices.values()]
        return dict(totals, with_progress=None if None in known else sum(known), per_device=devices)
