"""Offline RETURNOBS2 specification for one handoff. No commands or runtime state.

An immutable replacement represents an indivisible commit, not a storage
implementation. The identity of a hold is unique within its activation.
Physical clearance and the separate idle policy are external observations.
"""

from dataclasses import dataclass, replace


@dataclass(frozen=True)
class Scope:
    boot: int
    activation: int
    runtime: int
    generation: int
    hold_id: int


def valid_scope(scope):
    return (
        type(scope) is Scope
        and all(
            type(i) is int and i > 0
            for i in (scope.boot, scope.activation, scope.runtime, scope.hold_id)
        )
        and type(scope.generation) is int
        and scope.generation >= 0
    )


@dataclass(frozen=True)
class Receipt:
    scope: Scope
    decision: str


@dataclass(frozen=True)
class Snapshot:
    scope: Scope
    held: bool
    stopped: bool
    permitted: bool
    demand: bool
    requests_known: bool
    gpu_known: bool
    receipt: Receipt | None = None

    def eligible(self):
        return (
            self.stopped is True
            and self.permitted is True
            and self.requests_known is True
            and self.gpu_known is True
            and type(self.demand) is bool
        )


def recorded_decision(snapshot: Snapshot, expected: Scope) -> str:
    """Read the historical decision only. Unknown never authorizes a retry."""
    receipt = snapshot.receipt
    if (
        valid_scope(expected)
        and valid_scope(snapshot.scope)
        and type(receipt) is Receipt
        and valid_scope(receipt.scope)
        and receipt.scope == expected
        and receipt.decision in ("idle_check", "defer")
        and not (snapshot.scope == expected and snapshot.held is not False)
    ):
        return receipt.decision
    return "unknown"


def conditional_release(snapshot: Snapshot, expected: Scope) -> Snapshot:
    """Compare and record at the same instant, leaving the worker stopped."""
    if (
        not valid_scope(expected)
        or not valid_scope(snapshot.scope)
        or snapshot.scope != expected
        or snapshot.held is not True
        or not snapshot.eligible()
    ):
        return snapshot
    # A previous receipt is allowed on a different hold. A torn or
    # contradictory record for this hold cannot be silently replaced.
    if snapshot.receipt is not None:
        previous = snapshot.receipt
        if (
            type(previous) is not Receipt
            or not valid_scope(previous.scope)
            or previous.scope == expected
            or recorded_decision(snapshot, previous.scope) == "unknown"
        ):
            return snapshot
    decision = "defer" if snapshot.demand else "idle_check"
    return replace(snapshot, held=False, receipt=Receipt(expected, decision))


def idle_check(snapshot: Snapshot, expected: Scope, idle_confirmed: bool) -> bool:
    """Eligibility at a later observation, never evidence of a physical start."""
    return (
        valid_scope(snapshot.scope)
        and snapshot.scope == expected
        and snapshot.held is False
        and snapshot.eligible()
        and snapshot.demand is False
        and idle_confirmed is True
        and recorded_decision(snapshot, expected) != "unknown"
    )


def resume_observation(
    frames: tuple[Snapshot, ...],
    expected: Scope,
    *,
    idle_confirmed: bool,
    completed: bool,
) -> str:
    """Classify a synthetic resume attempt with ordered intervening events.

    A demand pulse or a new hold cancels this attempt even if the last
    frame looks idle again. A new idle check belongs to a different attempt.
    Frames carry the release identity, not a new running miner generation.
    """
    if not frames or not idle_check(frames[0], expected, idle_confirmed):
        return "deferred"
    for frame in frames[1:]:
        if (
            not idle_check(frame, expected, idle_confirmed)
            or frame.receipt != frames[0].receipt
        ):
            return "cancelled"
    return "consistent" if completed is True else "unconfirmed"
