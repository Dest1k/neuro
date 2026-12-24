"""Whole independent-series cohort scenarios on a fixed reliable calendar."""
from bisect import bisect_right
from dataclasses import dataclass
from fractions import Fraction

if __package__:
    from ..load211.load_model import Demand, _merged, evaluate, free_gaps
else:
    from load211.load_model import Demand, _merged, evaluate, free_gaps


@dataclass(frozen=True)
class Series:
    name: str
    demands: tuple

    def __post_init__(self):
        try:
            object.__setattr__(self, "demands", tuple(self.demands))
        except TypeError as exc:
            raise ValueError("expected an iterable of demands") from exc
        if type(self.name) is not str or not self.name or not self.demands:
            raise ValueError("a named nonempty series is required")
        previous_end = None
        for demand in self.demands:
            if not isinstance(demand, Demand) or demand.series != self.name:
                raise ValueError("series identity mismatch")
            if previous_end is not None and demand.start_ns < previous_end:
                raise ValueError("requests within one agent series must not overlap")
            previous_end = demand.end_ns


def _validated(series):
    if type(series) not in (tuple, list) or not series:
        raise ValueError("at least one independent series is required")
    if any(not isinstance(item, Series) for item in series):
        raise ValueError("expected Series inputs")
    names = [item.name for item in series]
    if len(set(names)) != len(names):
        raise ValueError("duplicate independent series")
    return tuple(series)


def clone_series(source, name, start_ns):
    """Clone a whole series with explicit new anchor and unchanged internal offsets."""
    if (not isinstance(source, Series) or type(name) is not str or not name
            or type(start_ns) is not int or start_ns < 0):
        raise ValueError("invalid clone")
    anchor = source.demands[0].start_ns
    rows = tuple(Demand(start_ns + row.start_ns - anchor,
                        start_ns + row.end_ns - anchor, name) for row in source.demands)
    return Series(name, rows)


def _measure(demands):
    events = []
    for row in demands:
        events.append((row.start_ns, 1))
        events.append((row.end_ns, -1))
    active = peak = concurrent_ns = overlap_pairs = 0
    previous = None
    for stamp, change in sorted(events, key=lambda row: (row[0], row[1])):
        if previous is not None and active >= 2:
            concurrent_ns += stamp - previous
        # Half-open intervals end before arrivals at the same instant.
        # Each pair is seen once, when its later member arrives.
        if change == 1:
            overlap_pairs += active
        active += change
        peak = max(peak, active)
        previous = stamp
    return peak, concurrent_ns, overlap_pairs


def _cohort(base, ratio, offsets):
    numerator, denominator = ratio
    if (type(numerator) is not int or type(denominator) is not int
            or min(numerator, denominator) <= 0 or numerator < denominator):
        raise ValueError("invalid cohort ratio")
    total = max(len(base), (len(base) * numerator + denominator - 1) // denominator)
    added = total - len(base)
    if type(offsets) not in (tuple, list) or len(offsets) != added:
        raise ValueError("one explicit start offset is required per added series")
    added_series = []
    for index, start_ns in enumerate(offsets):
        source = base[index % len(base)]
        added_series.append(clone_series(source, f"{source.name}-clone-{index}", start_ns))
    names = {series.name for series in base}
    if any(series.name in names for series in added_series):
        raise ValueError("clone name collides with an existing series")
    cohort = list(base) + added_series
    demands = [row for series in cohort for row in series.demands]
    return cohort, demands, added_series


def evaluate_cohorts(base, observations, neuro, srb, *, ratio=(3, 2), offset_variants,
                     profile="all", max_yield_ns=None, min_confirmations=0):
    """Evaluate explicit offset variants through unchanged LOAD211 at scale=1."""
    base = _validated(base)
    observations = _merged(observations)
    starts = [window.start_ns for window in observations]
    if type(offset_variants) not in (tuple, list) or not offset_variants:
        raise ValueError("at least one explicit offset variant is required")
    results = []
    base_count = sum(len(series.demands) for series in base)
    for variant, offsets in enumerate(offset_variants):
        cohort, demands, added = _cohort(base, ratio, offsets)
        for series in cohort:
            index = bisect_right(starts, series.demands[0].start_ns) - 1
            if index < 0 or series.demands[-1].end_ns > observations[index].end_ns:
                raise ValueError("a complete series must fit one reliable window")
        if added and (neuro.accepted_shares is not None or srb.accepted_shares is not None):
            raise ValueError("actual shares cannot confirm a synthetic expanded cohort")
        load = evaluate(observations, demands, neuro, srb, scale=(1, 1), profile=profile,
                        max_yield_ns=max_yield_ns, min_confirmations=min_confirmations)
        peak, concurrent_ns, overlap_pairs = _measure(demands)
        results.append(dict(profile=profile, variant=variant,
                            requested_ratio=Fraction(*ratio),
                            actual_client_ratio=Fraction(len(cohort), len(base)),
                            base_clients=len(base), total_clients=len(cohort),
                            added_clients=len(added), request_count=len(demands),
                            actual_request_ratio=Fraction(len(demands), base_count),
                            offsets=tuple(offsets),
                            sources=tuple(base[index % len(base)].name for index in range(len(added))),
                            free_gaps_ns=free_gaps(observations, demands),
                            busy_ns=load["busy_ns"], overlap_pairs=overlap_pairs,
                            overlap_excess_ns=sum(row.end_ns - row.start_ns for row in demands)
                                             - load["busy_ns"],
                            concurrent_time_ns=concurrent_ns, peak_concurrency=peak,
                            load211=load))
    return results
