"""Minimal CPU model of first-failure retention for the existing serialized step."""
from dataclasses import dataclass
from threading import RLock

LIMIT_NS = 50_000_000


class GapError(ValueError):
    pass


class OrderError(ValueError):
    pass


class AlreadyFailed(RuntimeError):
    pass


@dataclass(frozen=True)
class FirstFailure:
    origin: str
    phase: str
    event: object
    code: str
    read_id: int
    intervals_ns: object


class Witness:
    """Model one existing read per step; add no I/O to failure retention."""

    def __init__(self, read, *, previous_end, previous_at, observer=None):
        self.lock = RLock()
        self._read = read
        self._observer = observer
        self.phase = "idle"
        self.end = previous_end
        self.last_at = previous_at
        self.reads = 0
        self._first = None

    @property
    def first_failure(self):
        with self.lock:
            return self._first

    def step(self, origin, event=None):
        if origin not in ("watcher", "client") or event not in (None, "body"):
            raise ValueError("invalid model input")
        with self.lock:
            phase = self.phase
            if phase in ("failed", "opened"):
                raise AlreadyFailed("phase already failed")
            self.phase = "failed"
            intervals = None
            stage = "read"
            try:
                self.reads += 1
                row_at, begin, end = self._read(origin)
                intervals = (begin - self.end, end - begin, row_at - self.last_at)
                stage = "validation"
                if not begin <= row_at <= end or self.end >= begin or intervals[2] <= 0:
                    raise OrderError("non-increasing observation")
                if intervals[1] >= LIMIT_NS or intervals[2] >= LIMIT_NS:
                    raise GapError("strict observation gap")
                stage = "observe"
                if self._observer is not None:
                    self._observer()
                stage = "commit"
                self.phase = event or phase
                self.end, self.last_at = end, row_at
                return self.phase
            except BaseException as exc:
                if self._first is None:
                    if stage == "read":
                        code = "read_error"
                    elif stage == "observe":
                        code = "observe_error"
                    elif stage == "commit":
                        code = "step_error"
                    elif isinstance(exc, GapError):
                        code = "strict_gap"
                    elif isinstance(exc, OrderError):
                        code = "ordering_error"
                    else:
                        code = "validation_error"
                    self._first = FirstFailure(origin, phase, event, code,
                                               self.reads, intervals)
                raise
