"""Offline calendar model for one anonymized demand profile. No observed ACKs are invented."""
from dataclasses import dataclass
from fractions import Fraction

NS = 1_000_000_000


def _interval(value, name):
    if type(value) is not int or value < 0:
        raise ValueError(name + " must be a nonnegative integer")
    return value


def _rate(value, name):
    if type(value) is bool or type(value) not in (int, float, Fraction):
        raise ValueError(name + " must be numeric")
    try:
        result = Fraction(str(value))
    except (ValueError, OverflowError) as error:
        raise ValueError(name + " must be finite") from error
    if result < 0:
        raise ValueError(name + " must be nonnegative")
    return result


def _pair(start, end):
    _interval(start, "start_ns")
    _interval(end, "end_ns")
    if start >= end:
        raise ValueError("expected a nonempty half-open interval")


@dataclass(frozen=True)
class Observation:
    start_ns: int
    end_ns: int

    def __post_init__(self):
        _pair(self.start_ns, self.end_ns)


@dataclass(frozen=True)
class Demand:
    start_ns: int
    end_ns: int
    series: str

    def __post_init__(self):
        _pair(self.start_ns, self.end_ns)
        if type(self.series) is not str or not self.series:
            raise ValueError("series must be a nonempty anonymized identifier")


@dataclass(frozen=True)
class Miner:
    active_rate: object
    resume_ns: int = 0
    retained: object = 1
    busy_rate: object = 0
    yield_ns: int = 0
    accepted_shares: object = None

    def __post_init__(self):
        if _rate(self.active_rate, "active_rate") < 0:
            raise ValueError("invalid active rate")
        _interval(self.resume_ns, "resume_ns")
        retained = _rate(self.retained, "retained")
        if not 0 < retained <= 1:
            raise ValueError("retained must be in (0, 1]")
        _rate(self.busy_rate, "busy_rate")
        _interval(self.yield_ns, "yield_ns")
        if self.accepted_shares is not None:
            _interval(self.accepted_shares, "accepted_shares")


def _merged(observations):
    if any(not isinstance(item, Observation) for item in observations):
        raise ValueError("expected Observation inputs")
    merged = []
    for item in sorted(observations, key=lambda row: (row.start_ns, row.end_ns)):
        if not isinstance(item, Observation):
            raise ValueError("expected Observation inputs")
        if merged and item.start_ns <= merged[-1].end_ns:
            previous = merged.pop()
            merged.append(Observation(previous.start_ns, max(previous.end_ns, item.end_ns)))
        else:
            merged.append(item)
    return merged


def _inside(observations, demands):
    if not observations:
        if demands:
            raise ValueError("demand outside reliable observation")
        return observations
    if any(not isinstance(demand, Demand) for demand in demands):
        raise ValueError("expected Demand inputs")
    remaining = sorted(demands, key=lambda row: (row.start_ns, row.end_ns, row.series))
    for demand in remaining:
        if not any(row.start_ns <= demand.start_ns and demand.end_ns <= row.end_ns
                   for row in observations):
            raise ValueError("demand crosses an unreliable boundary")
    return remaining


def _blocks(demands):
    blocks = []
    for demand in demands:
        if blocks and demand.start_ns <= blocks[-1][1]:
            start, end, rows = blocks.pop()
            rows.append(demand)
            blocks.append((start, max(end, demand.end_ns), rows))
        else:
            blocks.append((demand.start_ns, demand.end_ns, [demand]))
    return blocks


def _round_ratio(value, numerator, denominator):
    return (2 * value * denominator + numerator) // (2 * numerator)


def scale_demand(observations, demands, numerator, denominator):
    """Compress inter-block gaps; intra-block offsets and durations are unchanged."""
    _interval(numerator, "scale numerator")
    _interval(denominator, "scale denominator")
    if numerator == 0 or denominator == 0:
        raise ValueError("scale must be positive")
    observed = _merged(observations)
    remaining = _inside(observed, demands)
    output = []
    largest_rounding = Fraction(0)
    for window in observed:
        rows = [row for row in remaining if window.start_ns <= row.start_ns
                and row.end_ns <= window.end_ns]
        previous_end = window.start_ns
        previous_scaled_end = window.start_ns
        for start, end, block in _blocks(rows):
            gap = start - previous_end
            scaled_gap = _round_ratio(gap, numerator, denominator)
            block_start = previous_scaled_end + scaled_gap
            exact_start = previous_scaled_end + Fraction(gap * denominator, numerator)
            largest_rounding = max(largest_rounding, abs(Fraction(block_start) - exact_start))
            for row in block:
                begin = block_start + row.start_ns - start
                output.append(Demand(begin, begin + row.end_ns - row.start_ns, row.series))
            block_end = block_start + end - start
            if block_end > window.end_ns:
                raise ValueError("scaled demand leaves reliable observation")
            previous_end = end
            previous_scaled_end = block_end
    return output, largest_rounding


def free_gaps(observations, demands):
    observed = _merged(observations)
    remaining = _inside(observed, demands)
    gaps = []
    for window in observed:
        cursor = window.start_ns
        for start, end, _ in _blocks([row for row in remaining if window.start_ns <= row.start_ns
                                      and row.end_ns <= window.end_ns]):
            if cursor < start:
                gaps.append((cursor, start))
            cursor = max(cursor, end)
        if cursor < window.end_ns:
            gaps.append((cursor, window.end_ns))
    return gaps


def peak_concurrency(demands):
    events = []
    for row in demands:
        events.append((row.start_ns, 1))
        events.append((row.end_ns, -1))
    active = peak = 0
    for _, change in sorted(events, key=lambda row: (row[0], row[1])):
        active += change
        peak = max(peak, active)
    return peak


def useful_free_ns(gaps, resume_ns):
    _interval(resume_ns, "resume_ns")
    return sum((max(0, end - start - resume_ns) for start, end in gaps), 0)


def _calendar(miner, busy_ns, free_ns, calendar_ns):
    retained = _rate(miner.retained, "retained")
    gross = (_rate(miner.busy_rate, "busy_rate") * Fraction(busy_ns, NS)
             + _rate(miner.active_rate, "active_rate") * Fraction(free_ns, NS))
    work = retained * gross
    return work, work * NS / calendar_ns


def required_ratio(neuro, srb, neuro_free_ns, srb_free_ns, busy_ns):
    """Minimum nonnegative NEURO/SRB active-rate ratio to reach at least parity."""
    for value, name in ((neuro_free_ns, "neuro_free_ns"), (srb_free_ns, "srb_free_ns"),
                        (busy_ns, "busy_ns")):
        _interval(value, name)
    srb_rate = _rate(srb.active_rate, "srb.active_rate")
    if srb_rate == 0:
        return None
    numerator = _rate(srb.retained, "srb.retained") * (
        srb_rate * srb_free_ns + _rate(srb.busy_rate, "srb.busy_rate") * busy_ns)
    numerator -= _rate(neuro.retained, "neuro.retained") * _rate(neuro.busy_rate, "neuro.busy_rate") * busy_ns
    numerator = max(0, numerator)
    denominator = _rate(neuro.retained, "neuro.retained") * neuro_free_ns * srb_rate
    if denominator == 0:
        return Fraction(0) if numerator == 0 else None
    return numerator / denominator


def _quality(miner, max_yield_ns, min_confirmations, scaled):
    if scaled and miner.accepted_shares is not None:
        raise ValueError("actual accepted shares cannot be assigned to a scaled scenario")
    service = None if max_yield_ns is None else miner.yield_ns <= max_yield_ns
    confirmations = (True if min_confirmations == 0 else
                     None if miner.accepted_shares is None else
                     miner.accepted_shares >= min_confirmations)
    if service is False or confirmations is False:
        overall = False
    elif service is None or confirmations is None:
        overall = None
    else:
        overall = True
    return dict(service_ok=service, confirmations_ok=confirmations, quality_ok=overall)


def evaluate(observations, demands, neuro, srb, *, scale=(1, 1), profile="all",
             max_yield_ns=None, min_confirmations=0):
    """Return exact model rates and parity; observed ACKs remain optional scale-1 metadata."""
    _interval(min_confirmations, "min_confirmations")
    if max_yield_ns is not None:
        _interval(max_yield_ns, "max_yield_ns")
    if type(profile) is not str or not profile:
        raise ValueError("profile must be a nonempty label")
    numerator, denominator = scale
    scaled = numerator != denominator
    scaled_rows, rounding = scale_demand(observations, demands, numerator, denominator)
    observed = _merged(observations)
    calendar_ns = sum(row.end_ns - row.start_ns for row in observed)
    if calendar_ns <= 0:
        raise ValueError("empty reliable observation")
    gaps = free_gaps(observed, scaled_rows)
    busy_ns = calendar_ns - sum(end - start for start, end in gaps)
    result = dict(profile=profile, scale=scale, max_rounding_delta_ns=rounding,
                  calendar_ns=calendar_ns, busy_ns=busy_ns,
                  request_count=len(scaled_rows), peak_concurrency=peak_concurrency(scaled_rows),
                  miners={})
    for name, miner in (("neuro", neuro), ("srb", srb)):
        free_ns = useful_free_ns(gaps, miner.resume_ns)
        work, rate = _calendar(miner, busy_ns, free_ns, calendar_ns)
        result["miners"][name] = dict(useful_free_ns=free_ns, retained_work=work,
                                     calendar_rate=rate,
                                     **_quality(miner, max_yield_ns, min_confirmations, scaled))
    result["parity_ratio"] = required_ratio(
        neuro, srb, result["miners"]["neuro"]["useful_free_ns"],
        result["miners"]["srb"]["useful_free_ns"], busy_ns)
    return result
