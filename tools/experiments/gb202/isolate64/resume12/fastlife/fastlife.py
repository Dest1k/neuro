"""Pure AUTH2 observation model. No dispatch, clock reads, retries or admission."""

from dataclasses import dataclass, replace
from enum import Enum, auto

TTL = 1_300_000_000
PPM = 1_000_000
SCALE = 65_536
CAP = 20_000
LAG = 30_000_000_000


class Phase(Enum):
    FAST = auto()
    STOP = auto()       # external guard owes cancellation
    CHECK = auto()      # reconcile without repeating an uncertain operation
    QUIET = auto()      # shutdown and kernel state independently verified
    HANDOVER = auto()   # once-only intent recorded, outcome not yet known
    UNKNOWN = auto()    # handover spent, read-only reconciliation
    ORDINARY = auto()   # ordinary profile independently observed
    FOREIGN = auto()    # never address an unknown or replacement instance


def ns(t):
    return type(t) is int and t >= 0


def yes(*checks):
    return all(flag is True for flag in checks)


@dataclass(frozen=True)
class Guard:
    # VM, boot, attempt, controller generation, monitor generation.
    scope: tuple[str, str, str, str, str]
    end: int            # unextendible deadline on the independent watchdog
    brake: int          # proven worst case from alarm to no accelerated rate
    closing_ppm: int    # bound on lag reduction, including source and drift
    local_ppm: int      # bound on local elapsed time gain vs the watchdog

    slew: int = 19_970  # isolated temporary profile, exact zero drift

    def __post_init__(self):
        if not (type(self.scope) is tuple and len(self.scope) == 5
                and all(type(x) is str and x for x in self.scope)
                and ns(self.slew) and 2_000 < self.slew <= 19_970
                and ns(self.end) and ns(self.brake) and 0 < self.brake < self.end
                and ns(self.closing_ppm) and self.closing_ppm >= CAP
                and ns(self.local_ppm) and self.local_ppm >= CAP):
            raise ValueError("unbound external watchdog")


@dataclass(frozen=True)
class Sample:
    guard: Guard
    start: int          # collection start, independent watchdog domain only
    mono_age: int       # conservative age at decision, local elapsed clocks
    boot_age: int
    current: bool
    continuous: bool
    independent: bool   # external watchdog armed, no automatic fast restart
    access_open: bool

    def expires(self, now):
        if not (ns(self.start) and self.start < now and ns(self.mono_age)
                and ns(self.boot_age) and min(self.mono_age, self.boot_age) > 0
                and yes(self.current, self.continuous, self.independent, self.access_open)):
            return now
        age = max(now - self.start, self.mono_age, self.boot_age)
        return now + (TTL - age) * PPM // (PPM + self.guard.local_ppm)


@dataclass(frozen=True)
class Fast:
    source: bool         # fresh accepted Spark evidence, independent upstream check
    sole: bool
    slew: int
    drift: int
    rate_scaled: int     # observed kernel tick + freq in scaled ppm
    relative_scaled: int # upper bound vs the verified pre-event base, same units
    lower: int           # full interval of source minus VM at collection start
    upper: int
    alarm: int           # actual armed trip, same independent watchdog domain


@dataclass(frozen=True)
class Stopped:
    revoked: bool
    no_jobs_or_writers: bool
    fast_disabled: bool
    kernel_readbacks: bool
    one_shot_accounted: bool
    safe_to_resume: bool


@dataclass(frozen=True)
class Ordinary:
    sole: bool
    fast_disabled: bool
    verified_config: bool
    safe_readbacks: bool
    slew: int
    actual_slew_scaled: int


@dataclass(frozen=True)
class State:
    guard: Guard
    now: int
    phase: Phase
    due: int = 0

    @property
    def gpu(self):
        return False

    def _time(self, now):
        if not ns(now) or now < self.now:
            raise ValueError("invalid watchdog clock")

    def alarm(self, now):
        """Independent timeout or explicit loss. Never gives a command to retry."""
        self._time(now)
        if self.phase is Phase.FAST:
            return State(self.guard, now, Phase.STOP)
        if self.phase is Phase.HANDOVER:
            return State(self.guard, now, Phase.UNKNOWN)
        if self.phase in (Phase.STOP, Phase.QUIET):
            return State(self.guard, now, Phase.CHECK)
        return replace(self, now=now)

    def see(self, now, sample, status):
        """One ordered observation. External guard also trips without new samples."""
        self._time(now)
        if self.phase is Phase.FOREIGN:
            return replace(self, now=now)
        if type(sample) is not Sample or type(sample.guard) is not Guard or sample.guard != self.guard:
            return State(self.guard, now, Phase.FOREIGN)
        expiry = sample.expires(now)
        recent = expiry > now and sample.start >= self.now
        if self.phase is Phase.FAST:
            if not (now < self.due and recent and type(status) is Fast
                    and yes(status.source, status.sole)
                    and ns(status.slew) and status.slew == self.guard.slew
                    and ns(status.drift) and status.drift == 0
                    and ns(status.rate_scaled) and status.rate_scaled == self.guard.slew * SCALE
                    and ns(status.relative_scaled) and status.rate_scaled <= status.relative_scaled <= CAP * SCALE
                    and ns(status.lower) and ns(status.upper) and 0 < status.lower <= status.upper <= LAG
                    and ns(status.alarm)):
                return self.alarm(now)
            crossing = sample.start + status.lower * PPM // self.guard.closing_ppm
            if now < status.alarm and status.alarm + self.guard.brake < min(
                expiry, crossing, self.guard.end
            ):
                return State(self.guard, now, Phase.FAST, status.alarm)
            return self.alarm(now)
        if self.phase in (Phase.STOP, Phase.CHECK) and type(status) is Stopped:
            if recent and yes(status.revoked, status.no_jobs_or_writers, status.fast_disabled,
                              status.kernel_readbacks, status.one_shot_accounted, status.safe_to_resume):
                return State(self.guard, now, Phase.QUIET, expiry)
        if self.phase in (Phase.HANDOVER, Phase.UNKNOWN) and type(status) is Ordinary:
            if (recent and yes(status.sole, status.fast_disabled, status.verified_config,
                               status.safe_readbacks) and ns(status.slew) and status.slew == 2000
                    and type(status.actual_slew_scaled) is int
                    and abs(status.actual_slew_scaled) <= 2000 * SCALE):
                return State(self.guard, now, Phase.ORDINARY)
        return self.alarm(now)

    def handover(self, now, guard, *, current):
        """Model a single externally serialized intent after a confirmed stop."""
        self._time(now)
        if (self.phase is not Phase.QUIET or now >= self.due or current is not True
                or type(guard) is not Guard or guard != self.guard):
            raise ValueError("no fresh stop proof")
        return State(self.guard, now, Phase.HANDOVER)


def confirmed(guard, now, sample, status, *, admitted):
    """Observe an already confirmed start, with all preconditions checked externally."""
    if type(guard) is not Guard or not ns(now):
        raise ValueError("missing guard")
    if admitted is not True:
        return State(guard, now, Phase.CHECK)
    return State(guard, 0, Phase.FAST, guard.end).see(now, sample, status)
