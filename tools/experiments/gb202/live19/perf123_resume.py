"""PERF123: one fresh observation for delivery settlement and resume admission.

The caller owns HOLD, real I/O, authorization and recovery. This isolated policy
performs no retry and publishes only through the supplied callback.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class FreshObservation:
    fresh_since_ns: int
    engine_idle: bool
    isolation_ok: bool
    hardware_ok: bool


def resume_after_delivery(*, delivered, revision, observe, publish, clock,
                          freshness_ns=250_000_000):
    """Use one observation after confirmed delivery for one positive publication.

    fresh_since_ns is the oldest timestamp among all required fresh inputs.
    Every callback runs synchronously. Operational refusals return False with
    no publication; callback exceptions propagate to the caller's fail-closed path.
    """
    if type(freshness_ns) is not int or freshness_ns <= 0:
        raise ValueError("invalid freshness bound")
    before = revision()
    if type(before) is not int or before < 0:
        raise ValueError("invalid demand revision")
    if delivered() is not True:
        return False
    started = clock()
    if type(started) is not int or started < 0:
        raise ValueError("invalid clock")
    sample = observe()
    fetched = clock()
    if type(fetched) is not int or fetched < started:
        raise ValueError("non-monotonic observation clock")

    valid = (type(sample) is FreshObservation
             and type(sample.fresh_since_ns) is int
             and started <= sample.fresh_since_ns <= fetched
             and sample.engine_idle is True
             and sample.isolation_ok is True
             and sample.hardware_ok is True
             and delivered() is True
             and revision() == before)
    if not valid:
        return False

    now = clock()
    if type(now) is not int or now < fetched:
        raise ValueError("non-monotonic publication clock")
    if (now - sample.fresh_since_ns >= freshness_ns
            or delivered() is not True or revision() != before):
        return False
    return publish() is True
