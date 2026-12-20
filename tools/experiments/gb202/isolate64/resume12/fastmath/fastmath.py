"""Pure AUTH2 arithmetic for isolated review, with integer ns and exact ratios.

No I/O, clock access, live policy changes, writer, or operational permit.
Each call requires trustworthy inputs. No proof of trace completeness is
possible from endpoint observations alone.
"""

from dataclasses import dataclass
from fractions import Fraction as F

PPM = 1_000_000
SCALE = 65536
DRIFT = 100
CAP = 20_000
MS = 1_000_000
TTL = 1_300_000_000
QUANT = F(1, SCALE)
# Two endpoint readings, each quantised to a nanosecond.
RES = 2


class Blocked(ValueError):
    pass


def check(ok, reason):
    if ok is not True:
        raise Blocked(reason)


def integer(x):
    return type(x) is int


def error_budget(x):
    check(type(x) in (int, F) and x >= 0, "missing or invalid error bound")
    return F(x)


@dataclass(frozen=True)
class Range:
    low: F
    high: F

    def __post_init__(self):
        check(all(type(x) in (int, F) for x in (self.low, self.high)), "exact interval")
        check(self.low <= self.high, "empty interval")

    def absolute(self):
        return max(abs(self.low), abs(self.high))


BASE = Range(-DRIFT, DRIFT)


def relative(rate, base):
    """ppm of excess elapsed time per second of baseline elapsed time."""
    check(base.absolute() <= DRIFT, "baseline outside profile")
    return Range(
        F(PPM * (rate.low - base.high), PPM + base.high),
        F(PPM * (rate.high - base.low), PPM + base.low),
    )


def projected(speed, uncertainty_ppm, base=BASE):
    """Worst signed envelope, including one freq LSB and supplied uncertainty.

    Use a narrow base only for a separately proven invariant starting rate.
    The contemporaneous chrony base can still vary over the whole +/-100 ppm.
    """
    check(integer(speed) and 0 <= speed <= CAP, "configured speed")
    u = error_budget(uncertainty_ppm) + QUANT
    lo = -DRIFT - F(speed * (PPM - DRIFT), PPM) - u
    hi = DRIFT + F(speed * (PPM + DRIFT), PPM) + u
    actual = Range(lo, hi)
    return actual, relative(actual, base)


def recommend(uncertainty_ppm, base=BASE):
    """Largest whole ppm that fits the given error budget on both scales."""
    low, high = 0, CAP + 1
    while low + 1 < high:
        speed = (low + high) // 2
        if all(r.absolute() <= CAP for r in projected(speed, uncertainty_ppm, base)):
            low = speed
        else:
            high = speed
    check(low > 0, "insufficient margin")
    return low


@dataclass(frozen=True)
class Rate:
    tick_us: int
    freq_scaled: int

    def ppm(self):
        check(integer(self.tick_us) and 9000 <= self.tick_us <= 11000, "tick")
        check(integer(self.freq_scaled) and abs(self.freq_scaled) <= 500 * SCALE, "freq")
        return (self.tick_us - 10_000) * 100 + F(self.freq_scaled, SCALE)


@dataclass(frozen=True)
class Stamp:
    boot: str
    mono: int           # midpoint of monotonic bracket
    uptime: int         # CLOCK_BOOTTIME
    real: int
    raw: int
    span: int           # width of whole acquisition bracket, ns
    rate: Rate
    step_guard_ok: bool  # independently armed throughout, no cancellation

    def validate(self):
        check(type(self.boot) is str and bool(self.boot), "boot ID")
        for t in (self.mono, self.uptime, self.real, self.raw):
            check(integer(t) and t >= 0, "timestamp")
        check(integer(self.span) and 0 <= self.span < MS // 2, "span")
        check(self.step_guard_ok, "step guard")
        self.rate.ppm()


@dataclass(frozen=True)
class Change:
    # Bounds on the effective transition, ns since the initial RAW sample.
    # Must include observation uncertainty and kernel actuation delay.
    earliest: int
    latest: int
    rate: Rate


@dataclass(frozen=True)
class Evidence:
    raw_ppm: Range
    relative_ppm: Range
    extra_ns: Range
    predicted_gain_ns: Range
    observed_gain_ns: Range


def elapsed(a, b):
    a.validate()
    b.validate()
    check(a.boot == b.boot, "boot changed")
    m, u, w, r = (b.mono - a.mono, b.uptime - a.uptime,
                  b.real - a.real, b.raw - a.raw)
    check(min(m, u, w, r) > 0 and RES < r < 3600 * 10**9, "clock reversed or stale")
    check(abs(u - m) < MS, "suspend")
    check(abs(w - m) < 3 * MS, "wall discontinuity")
    # Each non-monotonic clock was sampled inside the monotonic bracket.
    e = (a.span + 1) // 2 + (b.span + 1) // 2 + RES
    check(max(abs(u - m), abs(w - m)) <= e + RES, "outside acquisition bracket")
    check(m > e, "unresolved elapsed time")
    return m, r, e


def verify(a, b, changes, *, complete, kernel_error_ppm, base=BASE):
    """Check one observation interval in a separately verified single-writer run.

    complete denotes an externally checked exhaustive effective rate history,
    including an explicit empty tuple when the rate was unchanged. Unknown
    transitions are not silently interpolated. No deadline is issued here.
    """
    check(complete, "missing rate history")
    check(type(changes) is tuple, "immutable changes")
    err = error_budget(kernel_error_ppm)
    m, r, e = elapsed(a, b)
    actual = Range(F(PPM * (m - e - r - RES), r + RES),
                   F(PPM * (m + e - r + RES), r - RES))
    rel = relative(actual, base)
    check(actual.absolute() <= CAP, "measured RAW cap or uncertainty")
    check(rel.absolute() <= CAP, "measured baseline cap or uncertainty")
    extra = Range(
        m - e - F((r + RES) * (PPM + base.high), PPM),
        m + e - F((r - RES) * (PPM + base.low), PPM),
    )

    def commanded(rate):
        k = rate.ppm()
        bounds = Range(k - err, k + err)
        check(bounds.absolute() <= CAP, "instantaneous RAW cap")
        check(relative(bounds, base).absolute() <= CAP, "instantaneous baseline cap")
        return k

    # Integrate the commanded rate over RAW. At each change, bound the area
    # (previous - next) * unknown switch time by both ends of its bracket.
    rate = a.rate
    previous = commanded(rate)
    lower = upper = F(0)
    last = 0
    for change in changes:
        x, y = change.earliest, change.latest
        check(integer(x) and integer(y) and last < x <= y < r - RES, "transition order")
        rate = change.rate
        new = commanded(rate)
        shift = previous - new
        lower += min(shift * x, shift * y)
        upper += max(shift * x, shift * y)
        previous, last = new, y
    check(rate == b.rate, "unexplained final tick/freq")
    # Include the RAW quantisation and the supplied kernel tracking error.
    budget = abs(previous) * RES + err * (r + RES)
    predicted = Range((lower + previous * r - budget) / PPM,
                      (upper + previous * r + budget) / PPM)
    observed = Range(m - r - e - RES, m - r + e + RES)
    # Keep unexplained accumulated error strictly under the original 1 ms.
    blur = (predicted.high - predicted.low) / 2 + e + RES
    check(blur < MS, "unresolved frequency transition")
    check(predicted.low <= observed.high and observed.low <= predicted.high,
          "rate history inconsistent with RAW")
    return Evidence(actual, rel, extra, predicted, observed)


def baseline(a, b, *, complete, kernel_error_ppm):
    """Independently witnessed unchanged baseline. No clipping at +/-100."""
    trace = verify(a, b, (), complete=complete, kernel_error_ppm=kernel_error_ppm)
    check(abs(a.rate.ppm()) <= DRIFT and trace.raw_ppm.absolute() <= DRIFT,
          "baseline not established")
    return trace.raw_ppm


def return_window(readings, decision, *, older_boot_deadline_ns):
    """Additional deadline check only. Never substitutes for return validation.

    Initial stamp must include the earliest applicable origin.  An existing
    external cutoff, if any, can only shorten the budget.
    """
    check(type(readings) is tuple and len(readings) == 4, "four readings")
    first = readings[0]
    for a, b in zip(readings, readings[1:] + (decision,)):
        elapsed(a, b)
    mono, raw, uncertainty = elapsed(first, decision)
    check(integer(older_boot_deadline_ns), "external deadline")
    # MONOTONIC is a midpoint. BOOTTIME and RAW can be sampled anywhere
    # inside each bracket. Cover the earliest start and the latest finish.
    boot_end = decision.uptime + decision.span + RES
    check(boot_end < older_boot_deadline_ns, "earlier deadline")
    boot_age = boot_end - first.uptime + first.span
    # At the slowest allowed MONOTONIC rate a bracket spans more RAW ns.
    # An independently verified rate envelope and continuity are required.
    raw_width = F((first.span + decision.span + RES) * PPM, PPM - CAP)
    check(max(boot_age, mono + uncertainty, raw + raw_width + RES) < TTL, "expired")
