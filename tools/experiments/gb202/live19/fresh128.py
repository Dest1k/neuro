"""One shared fresh26 observation and one checked four-rank resume permit.

The caller owns the existing publisher lock and actual write. The permit must
be evaluated immediately before that write. No IO, retry or automatic recovery.
"""

from dataclasses import dataclass

RANKS = ("0", "1", "2", "3")
FRESH26_NS = 180_000_000


@dataclass(frozen=True)
class Fresh128Observation:
    fresh_since_ns: int
    engine_idle: bool
    isolation_ok: bool
    hardware_ok: bool
    ranks: tuple


def resume_fresh128(*, version, observe, delivered, revision, ranks,
                    no_old_grant, clock, publish, freshness_ns=FRESH26_NS):
    if (type(freshness_ns) is not int or not 0 < freshness_ns <= FRESH26_NS
            or type(version) is not tuple or len(version) != 2
            or any(type(item) is not int or item < 0 for item in version)):
        raise ValueError("invalid resume bound or version")
    started = clock()
    if type(started) is not int:
        raise ValueError("invalid clock")
    if revision() != version or delivered() is not True:
        return False
    sample = observe()
    fetched = clock()
    if type(fetched) is not int or fetched < started:
        raise ValueError("non-monotonic observation clock")
    valid = (type(sample) is Fresh128Observation
             and type(sample.fresh_since_ns) is int
             and sample.fresh_since_ns <= started
             and started - sample.fresh_since_ns < freshness_ns
             and sample.engine_idle is True
             and sample.isolation_ok is True
             and sample.hardware_ok is True
             and sample.ranks == RANKS)
    if not valid:
        return False
    permit_calls = 0
    granted = False

    def permit():
        nonlocal permit_calls, granted
        permit_calls += 1
        if permit_calls != 1:
            return False
        if (delivered() is not True or revision() != version
                or ranks() != RANKS or no_old_grant() is not True):
            return False
        now = clock()
        if type(now) is not int or now < fetched:
            raise ValueError("non-monotonic publication clock")
        if now - sample.fresh_since_ns >= freshness_ns:
            return False
        granted = True
        return True

    result = publish(permit)
    return result is True and permit_calls == 1 and granted
