"""Idle-only sensitivity example. No device, miner or pool input.

Durations use one common unit. Keep fractions exact up to display. The first
and last partial idle windows are unknown without explicit observation bounds.
"""

from fractions import Fraction


def nonnegative(x):
    if isinstance(x, bool) or not isinstance(x, (int, float, Fraction)):
        raise ValueError("expected a number")
    try:
        value = Fraction(str(x))
    except (ValueError, OverflowError) as error:
        raise ValueError("expected a finite number") from error
    if value < 0:
        raise ValueError("negative input")
    return value


def idle_gaps(busy):
    """Return only closed gaps between merged [start, end) busy intervals."""
    end = None
    gaps = []
    for start, stop in sorted((nonnegative(a), nonnegative(b)) for a, b in busy):
        if stop <= start:
            raise ValueError("invalid busy interval")
        if end is not None and start > end:
            gaps.append(start - end)
        end = stop if end is None else max(end, stop)
    return gaps


def useful_time(gaps, delay):
    """Each gap starts with a fresh resume. Unfinished resumes yield zero."""
    delay = nonnegative(delay)
    return sum((max(0, nonnegative(gap) - delay) for gap in gaps), Fraction(0))


def required_ratio(gaps, *, srb_delay, neuro_delay, retained):
    """Return active-rate parity relative to SRB, or None if NEURO cannot run.

    retained is the share of the specified SRB rate reaching its user.
    Set it to 1 if that rate already excludes fees.
    """
    retained = nonnegative(retained)
    if not 0 < retained <= 1:
        raise ValueError("retained must be in (0, 1]")
    gaps = tuple(gaps)
    srb = useful_time(gaps, srb_delay)
    neuro = useful_time(gaps, neuro_delay)
    return retained * srb / neuro if neuro else None


def example():
    srb_delay, neuro_delay = 5, Fraction(1, 10)
    windows = (2, 5, 10, 30, 60)
    print("Hypothetical only. Rates are constant after each resume.")
    print("gap_s    SRB_s    NEURO_s    parity_pct_gross    parity_pct_net")
    for gaps in [(g,) for g in windows] + [windows]:
        gross, net = (
            required_ratio(gaps, srb_delay=srb_delay, neuro_delay=neuro_delay, retained=f)
            for f in (Fraction(98, 100), 1)
        )
        print(
            gaps[0] if len(gaps) == 1 else "total",
            float(useful_time(gaps, srb_delay)),
            float(useful_time(gaps, neuro_delay)),
            f"{float(100 * gross):.2f}",
            f"{float(100 * net):.2f}",
        )
    combined = required_ratio(
        windows, srb_delay=srb_delay, neuro_delay=neuro_delay, retained=Fraction(98, 100)
    )
    print("rate_pct    tie_gap_s_gross    tie_gap_s_net    work_delta_pct_gross")
    for percent in (70, 75, 85, 90):
        r = Fraction(percent, 100)
        # Here SRB resumes later, and all four r values are below both f values.
        ties = [(f * srb_delay - r * neuro_delay) / (f - r) for f in (Fraction(98, 100), 1)]
        print(
            percent, *(f"{float(t):.4f}" for t in ties), f"{float(100 * (r / combined - 1)):+.2f}"
        )


if __name__ == "__main__":
    example()
