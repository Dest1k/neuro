# SPDX-License-Identifier: MIT
"""Bisect index for read-before-stamp counter bounds."""
from bisect import bisect_right


class SampleIndex:
    """Validate one samples list and answer read-before-stamp bounds."""

    __slots__ = ("_times", "_counts")

    def __init__(self, samples):
        if type(samples) not in (list, tuple) or len(samples) < 2:
            raise ValueError("expected at least two samples")

        times, counts = [], []
        previous_stamp = previous_count = -1
        for pair in samples:
            if type(pair) not in (list, tuple) or len(pair) != 2:
                raise ValueError("expected timestamp and cumulative count")
            stamp, count = pair
            if (type(stamp) is not int or type(count) is not int
                    or min(stamp, count) < 0):
                raise ValueError(
                    "expected nonnegative integer observations")
            if stamp <= previous_stamp or count < previous_count:
                raise ValueError("unordered samples or counter reset")
            times.append(stamp)
            counts.append(count)
            previous_stamp, previous_count = stamp, count

        self._times = tuple(times)
        self._counts = tuple(counts)

    def bounds(self, start, end):
        """Return read_before_stamp=True lower and upper bounds."""
        if (type(start) is not int or type(end) is not int
                or not 0 <= start < end):
            raise ValueError("invalid interval")

        times, counts = self._times, self._counts
        before_start = bisect_right(times, start)
        before_end = bisect_right(times, end)
        if before_start == 0 or before_end + 1 >= len(times):
            raise ValueError("samples must bracket both endpoints")

        lower = max(
            0, counts[before_end - 1] - counts[before_start + 1])
        upper = counts[before_end + 1] - counts[before_start - 1]
        return lower, upper
