# SPDX-License-Identifier: MIT
"""Paired DSpark pilot screen from anonymized, fixed-output synthetic clients.

Match client slots by planned input order, including their release offsets,
cache state and service profile. No text, user IDs, clock alignment across
runs, or estimates of individual token time are needed. Never grants work.
"""
from dataclasses import dataclass
from fractions import Fraction


def require(ok):
    if not ok:
        raise ValueError("incomplete or incomparable pilot")


@dataclass(frozen=True)
class Stream:
    start: int
    end: int
    # (delivery time, cumulative completion tokens). Supply only verified
    # visible content groups on the fixed, reasoning-free synthetic route.
    groups: tuple[tuple[int, int], ...]
    prompt: int
    cached: int
    output: int


@dataclass(frozen=True)
class Leg:
    # signature binds exact synthetic inputs, scheduled arrivals, cache recipe,
    # generation parameters, instrumentation and declared TP layout.
    signature: str
    run: str
    mode: str
    streams: tuple[Stream, ...]
    verified: bool  # caller verified all statuses, digests, isolation and EOF
    max_yield_ns: int | None


@dataclass(frozen=True)
class Metrics:
    ttfc_ns: int
    full_ns: int
    p95_gap_ns: int
    worst_gap_ns: int
    delivered_tps: Fraction
    groups: int
    group_sizes: tuple[int, ...]


def measure(s):
    require(type(s) is Stream and type(s.groups) is tuple and len(s.groups) >= 2)
    require(all(type(v) is int for v in (s.start, s.end, s.prompt, s.cached, s.output))
            and 0 <= s.start < s.end and 0 <= s.cached <= s.prompt and s.prompt > 0)
    previous = s.start
    count = 0
    sizes, gaps = [], []
    for stamp, cumulative in s.groups:
        require(type(stamp) is int and type(cumulative) is int
                and previous <= stamp <= s.end and count < cumulative <= s.output)
        if count:
            gaps.append(stamp - previous)
        sizes.append(cumulative - count)
        previous, count = stamp, cumulative
    first = s.groups[0][0]
    require(count == s.output and s.start < first < previous)
    p95 = sorted(gaps)[(95 * len(gaps) - 1) // 100]
    return Metrics(first - s.start, s.end - s.start, p95, max(gaps),
                   Fraction(s.output * 10**9, s.end - s.start), len(sizes), tuple(sizes))


def _summary(leg):
    require(type(leg) is Leg and leg.verified is True and type(leg.streams) is tuple
            and leg.streams and all(type(v) is str and v.strip() for v in (leg.signature, leg.run)))
    if leg.mode in ("HOLD", "partial"):
        require(type(leg.max_yield_ns) is int and leg.max_yield_ns >= 0)
    else:
        require(leg.mode in ("C", "observer") and leg.max_yield_ns is None)
    metrics = tuple(map(measure, leg.streams))
    signature = (leg.signature, tuple((s.prompt, s.cached, s.output) for s in leg.streams))
    elapsed = max(s.end for s in leg.streams) - min(s.start for s in leg.streams)
    return signature, metrics, Fraction(sum(s.output for s in leg.streams) * 10**9, elapsed)


@dataclass(frozen=True)
class Screen:
    signature: tuple
    controls: tuple
    candidate_mode: str
    yield_ns: int = 5_000_000

    def compare(self, candidate):
        signature, metrics, rate = _summary(candidate)
        require(signature == self.signature and candidate.mode == self.candidate_mode)
        failures = []
        if candidate.max_yield_ns is not None and candidate.max_yield_ns > self.yield_ns:
            failures.append("yield")
        for mode, run, baseline, reference_rate in self.controls:
            require(candidate.run != run)
            if 100 * rate < 97 * reference_rate:
                failures.append(f"{mode}/cohort_tps")
            for i, (actual, ref) in enumerate(zip(metrics, baseline)):
                for key in ("ttfc_ns", "full_ns", "p95_gap_ns", "worst_gap_ns"):
                    if 100 * getattr(actual, key) > 105 * getattr(ref, key):
                        failures.append(f"{mode}/{i}/{key}")
                if 100 * actual.delivered_tps < 97 * ref.delivered_tps:
                    failures.append(f"{mode}/{i}/delivered_tps")
        return dict(pilot_within_bounds=not failures, failures=tuple(failures),
                    cohort_tps=rate, streams=metrics, tail_acceptance=None)


def freeze(clean, hold=None):
    """Call before the candidate. C alone screens observer overhead."""
    require(clean.mode == "C")
    signature, metrics, rate = _summary(clean)
    refs = [(clean.mode, clean.run, metrics, rate)]
    if hold is not None:
        sig, values, speed = _summary(hold)
        require(hold.mode == "HOLD" and sig == signature and hold.run != clean.run
                and hold.max_yield_ns <= 5_000_000)
        refs.append((hold.mode, hold.run, values, speed))
    return Screen(signature, tuple(refs), "observer" if hold is None else "partial")
