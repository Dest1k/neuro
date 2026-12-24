"""Verify one operation's BOOTTIME bounds. This module cannot arm a timer.

The operator authenticates the plan and the independent timer's readback
separately. No operation, generation or deadline is inferred from a sample.
"""
from dataclasses import dataclass


class _Archive:
    """Only for rechecking records and fixtures predating explicit plans."""
    duration_ns = 300_000_000_000
    max_lease_ns = 125_000_000_000
    drain_ns = 55_000_000_000


ARCHIVE = _Archive()


def _positive(*values):
    if not all(type(v) is int and v > 0 for v in values):
        raise ValueError("expected positive integer nanoseconds")


@dataclass(frozen=True, kw_only=True)
class WindowPlan:
    operation: str
    generation: str | int
    start_ns: int
    deadline_ns: int
    reserve_ns: int
    drain_ns: int
    lease_end_ns: int

    def __post_init__(self):
        if type(self.operation) is not str or not self.operation.strip():
            raise ValueError("missing operation")
        if not ((type(self.generation) is str and self.generation.strip()) or
                (type(self.generation) is int and self.generation > 0)):
            raise ValueError("invalid operation generation")
        _positive(self.start_ns, self.deadline_ns, self.reserve_ns,
                  self.drain_ns, self.lease_end_ns)
        if self.lease_end_ns >= 10**19:
            raise ValueError("gateway interval exceeds its 19-digit wire field")
        if not (self.start_ns + self.drain_ns < self.lease_end_ns <= self.deadline_ns
                and self.drain_ns + self.reserve_ns < self.duration_ns):
            raise ValueError("insufficient operation or recovery budget")

    @property
    def lease(self):
        return self.start_ns, self.lease_end_ns

    @property
    def duration_ns(self):
        return self.deadline_ns - self.start_ns

    @property
    def max_lease_ns(self):
        return self.lease_end_ns - self.start_ns

    def arm(self, *, operation, generation, requested_due_ns, timer_due_ns,
            confirmed_ns, independent):
        return ArmedWindow(plan=self, operation=operation, generation=generation,
                           requested_due_ns=requested_due_ns, timer_due_ns=timer_due_ns,
                           confirmed_ns=confirmed_ns, independent=independent)


@dataclass(frozen=True, kw_only=True)
class ArmedWindow:
    """Timer evidence. A changed plan still needs a fresh gateway observation."""
    plan: WindowPlan
    operation: str
    generation: str | int
    requested_due_ns: int
    timer_due_ns: int
    confirmed_ns: int
    independent: bool
    previous: "ArmedWindow | None" = None

    def __post_init__(self):
        p = self.plan
        if (type(p) is not WindowPlan or type(self.operation) is not str
                or self.operation != p.operation or type(self.generation) is not type(p.generation)
                or self.generation != p.generation):
            raise ValueError("timer belongs to another operation")
        _positive(self.requested_due_ns, self.timer_due_ns, self.confirmed_ns)
        if (self.independent is not True or self.timer_due_ns != self.requested_due_ns
                or not p.start_ns + p.drain_ns < self.timer_due_ns < p.lease_end_ns
                or self.timer_due_ns + p.reserve_ns > p.deadline_ns):
            raise ValueError("unverified timer or insufficient recovery reserve")
        prev = self.previous
        if prev is None:
            if self.confirmed_ns >= p.start_ns:
                raise ValueError("timer must be independently armed before closure")
            return
        if (type(prev) is not ArmedWindow or self.operation != prev.operation
                or self.generation != prev.generation or p.start_ns != prev.plan.start_ns
                or not p.start_ns <= self.confirmed_ns < prev.timer_due_ns
                or self.confirmed_ns <= prev.confirmed_ns
                or p.reserve_ns < prev.plan.reserve_ns or p.drain_ns < prev.plan.drain_ns
                or p.deadline_ns <= prev.plan.deadline_ns
                or p.lease_end_ns <= prev.plan.lease_end_ns
                or self.timer_due_ns <= prev.timer_due_ns):
            raise ValueError("invalid change to armed window")

    def extend(self, new_plan, *, operation, generation, requested_due_ns,
               timer_due_ns, confirmed_ns, independent):
        return ArmedWindow(plan=new_plan, previous=self, operation=operation,
                           generation=generation, requested_due_ns=requested_due_ns,
                           timer_due_ns=timer_due_ns, confirmed_ns=confirmed_ns,
                           independent=independent)
