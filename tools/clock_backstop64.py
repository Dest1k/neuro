"""Pure VM rollback policy. No I/O, services, capability acquisition or clocks.

The caller supplies immutable observations, actual hard upper bounds, and a
single fenced rate writer. This module cannot establish those prerequisites.
It never confers UTC or GPU admission. Every duration is an integer ns.
"""

from dataclasses import dataclass

NS = 1_000_000_000
MS = 1_000_000
TTL = 1300 * MS
SCALE = 1 << 16
RATE_ONLY = 0x4000 | 0x0002  # ADJ_TICK | ADJ_FREQUENCY on Linux
TIME_ERROR = 5
STA_UNSYNC = 0x40
STA_NANO = 0x2000
MAXERROR_US = 16_000_000


class Blocked(ValueError):
    """Incomplete recovery. Never use as a success or a token for another try."""


def require(value, reason):
    if value is not True:
        raise Blocked(reason)


def number(n):
    require(type(n) is int and n >= 0, "integer-ns")
    return n


@dataclass(frozen=True)
class Rate:
    tick_us: int
    freq_scaled: int

    def scaled(self):
        require(type(self.tick_us) is int and 9000 <= self.tick_us <= 11000, "tick")
        require(
            type(self.freq_scaled) is int and abs(self.freq_scaled) <= 500 * SCALE,
            "frequency",
        )
        return (self.tick_us - 10_000) * 100 * SCALE + self.freq_scaled


@dataclass(frozen=True)
class Baseline:
    """Taken before the trial, with the old regulator stopped and verified."""

    window: str
    boot: str
    rate: Rate
    sealed: bool
    status: int | None = None  # Required for review of a stopped regulator.


@dataclass(frozen=True)
class Reading:
    window: str
    boot: str
    boot_ns: int
    mono_ns: int
    wall_ns: int
    raw_ns: int
    rate: Rate
    state: int
    status: int
    maxerror_us: int
    # True only after withdrawal of the trial lease, process tree gone,
    # no restart or pending start and all other clock writers excluded.
    fenced: bool
    writers_absent: bool
    no_pending_change: bool


def check(base, r):
    require(base.sealed, "missing-baseline")
    for field in ("boot", "window"):
        key = getattr(base, field)
        require(
            type(key) is str and bool(key) and key == getattr(r, field),
            "wrong-" + field,
        )
    require(abs(base.rate.scaled()) <= 100 * SCALE, "baseline-rate")
    require(r.fenced, "lease-still-valid")
    require(r.writers_absent, "writer-not-gone")
    require(r.no_pending_change, "job-or-phase-pending")
    # TIME_ERROR/STA_UNSYNC can be the original condition. Never infer UTC.
    require(type(r.state) is int and r.state in (0, 5), "kernel-state")
    require(
        type(r.status) is int and 0 <= r.status <= 0xFFFF and not r.status & 0x830,
        "leap-or-clock-error",
    )
    require(
        type(r.maxerror_us) is int and 0 <= r.maxerror_us <= MAXERROR_US,
        "kernel-maxerror",
    )
    for name in ("boot_ns", "mono_ns", "wall_ns", "raw_ns"):
        number(getattr(r, name))
    require(4 * abs(r.rate.scaled()) <= 8401 * SCALE, "out-of-profile-rate")


def continuity(a, b):
    mono = b.mono_ns - a.mono_ns
    boot = b.boot_ns - a.boot_ns
    raw = b.raw_ns - a.raw_ns
    wall = b.wall_ns - a.wall_ns
    require(mono < TTL and boot < TTL, "interval-expired")
    require(0 < mono and 0 < boot and abs(mono - boot) < MS, "gap-or-suspend")
    require(wall >= 0 and abs(wall - mono) < 3 * MS, "wall-discontinuity")
    require(
        raw >= 0 and abs(raw - mono) * 1_000_000 <= raw * 2101 + MS * 1_000_000,
        "raw-discontinuity",
    )


def rate_request(base, a, b):
    """Return no write when within 100.1 ppm, else exactly two saved fields.

    Only an independently authorised adapter may consume this result. The
    adapter must recheck the same fence before its single rate-only operation
    under exclusive ownership. A syscall error or timeout is indeterminate.
    """
    for r in (a, b):
        check(base, r)
    continuity(a, b)
    require(a.rate == b.rate, "unstable-rate")
    if 10 * abs(b.rate.scaled()) <= 1001 * SCALE:
        return None
    # No kernel PLL/PPS or FLL may coexist with a rate restoration.
    require(not (a.status | b.status) & 0xF, "frequency-controller")
    return {
        "modes": RATE_ONLY,
        "tick": base.rate.tick_us,
        "freq": base.rate.freq_scaled,
    }


def _rate_only_check(base, before, after, *, write_confirmed):
    """Require paired independent readbacks even after nominal service exit."""
    a, b = before
    c, d = after
    request = rate_request(base, a, b)
    require(write_confirmed is (request is not None), "write-indeterminate")
    expected = base.rate if request is not None else b.rate
    for prior, r in ((b, c), (c, d)):
        check(base, r)
        continuity(prior, r)
        require(r.rate == expected, "readback-mismatch")
        require(10 * abs(r.rate.scaled()) <= 1001 * SCALE, "return-rate")
    continuity(a, d)
    return expected


@dataclass(frozen=True)
class Guard:
    """Inputs require independent evidence. Missing evidence is never inferred."""

    window: str
    boot: str
    generation: str
    withdrawn: bool
    persistent_holds: bool
    old_start_paths_excluded: bool
    new_start_paths_excluded: bool
    jobs_and_cgroups_empty: bool
    other_writers_excluded: bool
    no_scheduled_jump: bool
    kernel_residual_excluded: bool
    clock_api_not_required: bool


@dataclass(frozen=True)
class Snapshot:
    generation: str
    reading: Reading
    # Zero in either time unit is a necessary, not sufficient, condition.
    offset_native: int | None
    single_remaining_us: int | None
    # Independent corroboration of the paired read, not the offset itself.
    same_identity_state_rate: bool
    span_ns: int | None = None


@dataclass(frozen=True)
class Result:
    state: str = "temporary-regulators-stopped"
    unresolved: bool = True
    old_verified: bool = False
    full_rollback: bool = False
    synchronized: bool = False
    gpu_ok: bool = False


def review(base, guard, rows, *, write_confirmed, now_boot_ns):
    """Review a synthetic trace only. This cannot generate an operating permit."""
    require(guard.window == base.window and guard.boot == base.boot, "scope")
    require(type(guard.generation) is str and bool(guard.generation), "generation")
    for key in (
        "withdrawn",
        "persistent_holds",
        "old_start_paths_excluded",
        "new_start_paths_excluded",
        "jobs_and_cgroups_empty",
        "other_writers_excluded",
        "no_scheduled_jump",
        "kernel_residual_excluded",
        "clock_api_not_required",
    ):
        require(getattr(guard, key), key)
    require(type(rows) is tuple and len(rows) == 4, "four-snapshots")
    for row in rows:
        require(row.generation == guard.generation, "stale-generation")
        require(row.same_identity_state_rate, "inconsistent-phase-pair")
        require(type(row.span_ns) is int and 0 <= row.span_ns < MS // 2, "read-span")
        r = row.reading
        check(base, r)
        # In particular check all four samples in the no-write branch too.
        require(not (r.status & 0x0F), "pll-pps-fll")
        require(type(row.offset_native) is int and row.offset_native == 0, "offset")
        require(
            type(row.single_remaining_us) is int and row.single_remaining_us == 0,
            "single-shot",
        )
        require(
            type(r.rate.tick_us) is int and type(r.rate.freq_scaled) is int,
            "invalid-rate",
        )
    a, b, c, d = (x.reading for x in rows)
    # Reuse the existing thresholds, continuity, scope and write receipt policy.
    expected = _rate_only_check(base, (a, b), (c, d), write_confirmed=write_confirmed)
    # Conservative fixture. A different rate after an unclean exit might still
    # include an outstanding slew even if the absolute rate is below 100.1 ppm.
    require(expected == base.rate, "changed-base-or-residual-slew")
    # CLOCK2: even with no residual slew, the kernel or timedated can still
    # report sync without a source. This only inspects the two post-stop reads.
    require(
        type(base.status) is int and base.status in (STA_UNSYNC, STA_UNSYNC | STA_NANO),
        "baseline-status",
    )
    for r in (c, d):
        require(r.state == TIME_ERROR and r.status == base.status, "stale-kernel-sync")
        require(r.maxerror_us == MAXERROR_US, "stale-timedated-sync")
    require(d.boot_ns <= number(now_boot_ns) < a.boot_ns + TTL, "expired")
    return Result()
