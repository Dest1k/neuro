"""Offline MAINTBOOT1 evidence review. No system queries or admission decisions."""

from dataclasses import dataclass
from errno import ENOENT


@dataclass(frozen=True)
class CycleHistory:
    """Observations from one boot up to the exact failed check, including manual jobs."""

    boot: str
    through_check: str
    covered_from_boot: bool
    previously_regular: bool | None
    started: int | None
    succeeded: int | None
    failed: int | None
    interrupted: int | None


def missing_phase(
    *,
    boot: str | None,
    check: str | None,
    stage: str | None,
    error_number: int | None,
    history: CycleHistory | None,
) -> str:
    """Classify timing only. A later existence probe cannot locate an earlier error."""
    if stage != "stat6" or type(error_number) is not int or error_number != ENOENT:
        return "UNLOCATED"
    unknown = "MISSING_CAUSE_UNKNOWN"
    if (
        type(boot) is not str
        or not boot.strip()
        or type(check) is not str
        or not check.strip()
        or type(history) is not CycleHistory
        or history.boot != boot
        or history.through_check != check
    ):
        return unknown
    # Positive observation is possible even with gaps. It says nothing about
    # what removed the object or whether a particular job was responsible.
    if history.previously_regular is True:
        return "MISSING_AFTER_SEEN"
    if history.previously_regular is not False or history.covered_from_boot is not True:
        return unknown
    counts = (history.started, history.succeeded, history.failed, history.interrupted)
    if any(type(n) is not int or n < 0 for n in counts):
        return unknown
    # No completed cycle does not exclude an attempt still running or interrupted.
    if history.failed or history.interrupted or history.started != history.succeeded:
        return unknown
    return "MISSING_BEFORE_CYCLE" if history.started == 0 else "MISSING_AFTER_CYCLE"


@dataclass(frozen=True)
class ClockBounds:
    lower_ns: int
    upper_ns: int

    @property
    def inside_interval(self) -> bool:
        return 0 < self.lower_ns <= self.upper_ns < 20_000_000_000


def offset_bounds(
    *,
    sent_ns: int,
    guest_ns: int,
    received_ns: int,
    uncertainty_ns: int,
    same_boot: bool,
    stable_clocks: bool,
) -> ClockBounds | None:
    """Bound operator minus guest for one bracketed reading, with no RTT symmetry.

    Callers must establish request identity and stable monotonic timelines.
    Uncertainty bounds the combined timestamp and clock errors on either side.
    """
    if same_boot is not True or stable_clocks is not True:
        return None
    stamps = (sent_ns, guest_ns, received_ns, uncertainty_ns)
    if any(type(t) is not int or t < 0 for t in stamps) or sent_ns > received_ns:
        return None
    return ClockBounds(
        sent_ns - guest_ns - uncertainty_ns, received_ns - guest_ns + uncertainty_ns
    )
