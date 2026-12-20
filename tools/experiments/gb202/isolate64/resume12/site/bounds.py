"""Offline lower and upper observations, not live permissions. All inputs in ns."""
from dataclasses import dataclass

NS = 1_000_000_000
TTL = 1_300_000_000
PPM = 1_000_000


def ordered(*t):
    if any(type(x) is not int or x < 0 for x in t) or any(b <= a for a, b in zip(t, t[1:])):
        raise ValueError("invalid timestamp order")


@dataclass(frozen=True)
class Window:
    """Conservative common domain, with earliest expiries and latest effect times.

    Inputs include start uncertainty. A later arm can only shrink the allowance.
    The separate external bounds and the boot identity must be established first.
    """
    element: int
    arm_access: int
    arm_return: int
    cut: int
    external_access_end: int
    external_window_end: int

    def residual(self):
        starts = self.element, self.arm_access, self.arm_return, self.cut
        for start in starts:
            ordered(start, self.external_access_end)
            ordered(start, self.external_window_end)
        if max(starts) > self.cut:
            raise ValueError("not armed before cut")
        release = min(self.element+125*NS, self.external_access_end, self.external_window_end)
        restore = min(self.cut+300*NS, self.external_window_end)
        return min(19*NS, release-self.arm_access-106*NS), min(123*NS, restore-self.arm_return-177*NS)

    def within(self, access, recovery):
        a, b = self.residual()
        return all(type(x) is int and 0 < x < y for x, y in ((access, a), (recovery, b)))


def observed(last, alarm, dispatch, effect, begin, first, decision):
    """Treat the final synthetic heartbeat optimistically as collection start.

    Even this optimistic mapping can rule out a given combined path. A positive
    observed margin does not establish freshness, a bound or authorization.
    """
    ordered(last, alarm, begin, first, dispatch, effect, decision)
    return dict(lease_age=alarm-last, preparation=begin-alarm, before_write=dispatch-begin,
                brake_lower=dispatch-alarm, brake_upper=effect-alarm,
                effect_lower=dispatch-last, effect_upper=effect-last,
                observed_margin=TTL-(effect-last), local_elapsed=decision-begin,
                local_margin=TTL-(decision-begin), from_first=decision-first,
                exceeds_even_at_entry=dispatch-last >= TTL)


def conservative_stop(fresh_age, trigger, brake, clock_ppm, lag, catchup_ppm, hard):
    """Known upper durations after snapshot, lag lower bound at start. Integer ns."""
    if any(type(x) is not int or x <= 0 for x in
           (fresh_age, trigger, brake, clock_ppm, lag, catchup_ppm, hard)):
        return False
    if min(clock_ppm, catchup_ppm) < 20_000 or lag > 30*NS:
        return False
    # fresh_age bounds the maximum of local and independent age.
    expires = (TTL-fresh_age)*PPM//(PPM+clock_ppm)
    crossing = lag*PPM//catchup_ppm-fresh_age
    return trigger+brake < min(expires, crossing, hard)
