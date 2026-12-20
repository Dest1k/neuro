"""Pure, sequential specification. No clock reads, timers, writes or authority."""

from dataclasses import dataclass, replace
from enum import Enum, auto

NS = 1_000_000_000
OPEN, TTL, DECIDE, UNDO = 105 * NS, 1_300_000_000, 165 * NS, 176 * NS


class Decision(Enum):
    PENDING = auto()
    KEEP = auto()
    RETURN = auto()
    UNKNOWN = auto()


class Event(Enum):
    NORMAL = auto()       # start release, possibly hangs before deletion
    ABSENT = auto()       # independent readback after blocking late activation
    TIMER = auto()        # 105 s fallback
    COMMIT = auto()       # single atomic decision point
    CANCEL = auto()       # stop, fault or explicit rollback
    UNDO = auto()         # 176 s independent fallback
    LOST = auto()         # authoritative decision inaccessible or ambiguous


@dataclass(frozen=True)
class Scope:
    attempt: str
    boot: str
    bundle: str


@dataclass(frozen=True)
class Proof:
    scope: Scope
    generation: str
    started: int          # start of status collection in the same time domain
    observed: int
    current: bool
    time_policy: bool
    external_fresh: bool
    unrevoked: bool
    response: bool
    services: bool
    hardware: bool
    protections: bool
    miner: bool


def number(n):
    return type(n) is int and n >= 0


def valid(scope):
    return type(scope) is Scope and all(
        type(item) is str and item for item in (scope.attempt, scope.boot, scope.bundle)
    )


@dataclass(frozen=True)
class State:
    scope: Scope
    generation: str
    now: int = 0
    release: bool = False
    opened: int | None = None
    decision: Decision = Decision.PENDING

    def __post_init__(self):
        if not valid(self.scope) or type(self.generation) is not str or not self.generation:
            raise ValueError("unbound attempt")
        if not number(self.now) or type(self.release) is not bool or type(self.decision) is not Decision:
            raise ValueError("malformed state")
        if self.opened is not None and not (
            self.release and number(self.opened) and self.opened <= self.now
        ):
            raise ValueError("invalid readback")
        if self.decision is Decision.KEEP and (self.opened is None or self.opened >= OPEN):
            raise ValueError("no timely normal release")

    @property
    def needs_open(self):
        """Independent obligation. No permission to delete or retry any object."""
        return self.release and self.opened is None

    def _accept(self, proof, now):
        return (
            type(proof) is Proof and valid(proof.scope) and proof.scope == self.scope
            and type(proof.generation) is str and proof.generation == self.generation
            and self.opened is not None and self.opened < OPEN and now < DECIDE
            and number(proof.started) and number(proof.observed)
            and self.opened <= proof.started < proof.observed <= now
            and now - proof.started < TTL
            and all(b is True for b in (
                proof.current, proof.time_policy, proof.external_fresh, proof.unrevoked,
                proof.response, proof.services, proof.hardware, proof.protections, proof.miner,
            ))
        )

    def step(self, event, scope, now, proof=None):
        """One linearized observation in elapsed ns. Competing callers see one winner."""
        if not valid(scope) or scope != self.scope:
            raise ValueError("foreign observation")
        if type(event) is not Event or not number(now) or now < self.now:
            raise ValueError("invalid event or time")
        if (event is Event.TIMER and now < OPEN) or (event is Event.UNDO and now < UNDO):
            raise ValueError("early timer")
        s = replace(self, now=now)
        # A late callback cannot extend an expired lease. A release intent alone
        # never suppresses the fallback, even if the table might already be gone.
        if s.decision is Decision.PENDING:
            if event is Event.LOST:
                s = replace(s, release=True, decision=Decision.UNKNOWN)
            elif (event in (Event.CANCEL, Event.UNDO) or now >= DECIDE
                  or (now >= OPEN and s.opened is None)):
                s = replace(s, release=True, decision=Decision.RETURN)
            elif event is Event.COMMIT:
                result = Decision.KEEP if s._accept(proof, now) else Decision.RETURN
                s = replace(s, release=True, decision=result)
            elif event is Event.NORMAL:
                s = replace(s, release=True)
        if event is Event.ABSENT:
            if not s.release:
                raise ValueError("no fence against late activation")
            if s.opened is None:
                s = replace(s, opened=now)
        return s
