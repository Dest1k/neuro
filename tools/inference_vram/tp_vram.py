"""Offline-testable TP4 worker probe. No torch/NVML imports, logging, transport or CLI.

Call from the owning thread in an already initialized worker. Only begin_wave
mutates allocator statistics. Keep Point objects private and export public()
or aggregate() only. The caller owns identity discovery, barriers and sampling.
"""
from dataclasses import dataclass
import os
import time
import uuid

_FIELDS = ("allocated", "reserved", "inactive_split")
_COUNTERS = frozenset(key + suffix for key in _FIELDS for suffix in ("", "_peak"))
_PHASES = ("baseline", "prefill", "decode", "idle")
_TREND = ("allocated", "reserved", "inactive_split", "pid_outside_reserved",
          "other_gpu_used", "free")


class _Rejected(Exception):
    pass


def _check(ok, code):
    if not ok:
        raise _Rejected(code)


def _uint(v):
    _check(type(v) is int and 0 <= v < 2**63, "invalid_integer")
    return v


def _uuid(v):
    if type(v) is bytes and len(v) == 16:
        u = uuid.UUID(bytes=v)
    elif type(v) is uuid.UUID:
        u = v
    else:
        if type(v) is bytes:
            v = v.decode("ascii")
        _check(type(v) is str, "uuid_unknown")
        if v.startswith("GPU-"):
            v = v[4:]
        u = uuid.UUID(v)
        _check(v.lower() in (str(u), u.hex), "uuid_unknown")
    _check(u.int != 0, "uuid_unknown")
    return u.hex


@dataclass(frozen=True, repr=False)
class Binding:
    """Trusted launch plan. Never include these private identifiers in reports."""
    rank: int
    device: int
    gpu_uuid: str
    local_pid: int
    host_pid: int
    start_ticks: int
    clock_domain: str


def _validate(binding):
    _check(type(binding) is Binding and _uint(binding.rank) < 4, "rank")
    _uint(binding.device)
    _uuid(binding.gpu_uuid)
    _check(all(_uint(x) > 0 for x in (binding.local_pid, binding.host_pid, binding.start_ticks)),
           "process")
    _check(type(binding.clock_domain) is str and 0 < len(binding.clock_domain) <= 128,
           "clock_domain")


def _bad(code):
    return {"ok": False, "error": code, "bytes": None}


@dataclass(frozen=True, repr=False)
class Point:
    _binding: Binding
    _wave: int
    _phase: str
    _begin: int
    _end: int
    _values: tuple
    _reset_wave: int
    _error: str = ""

    def public(self):
        if self._error:
            return _bad(self._error)
        try:
            values = _validated_values(self)
        except Exception:
            return _bad("invalid_point")
        return dict(ok=True, rank=self._binding.rank, wave=self._wave, phase=self._phase,
                    reset_wave=self._reset_wave or None,
                    span_ns=self._end - self._begin, bytes=values)


def _unknown(code):
    return Point(None, 0, "", 0, 0, (), 0, code)


def _stats(cuda, device):
    stats = cuda.memory_stats(device)
    return _worker_values(tuple(
        (key + suffix, stats[key + "_bytes.all." + tail])
        for key in _FIELDS for suffix, tail in (("", "current"), ("_peak", "peak"))))


def _worker_values(pairs):
    """Apply the same checks to fresh reads and saved worker samples."""
    result = dict(pairs)
    _check(len(pairs) == len(result) and result.keys() == _COUNTERS, "incomplete_stats")
    for key in _FIELDS:
        _check(_uint(result[key]) <= _uint(result[key + "_peak"]), "inconsistent_peak")
    _check(result["allocated"] + result["inactive_split"] <= result["reserved"]
           and max(result["allocated_peak"], result["inactive_split_peak"])
           <= result["reserved_peak"], "allocator_accounting")
    return result


def _account(b, board, stats):
    _check(board["full_gpu"] is True and board["complete"] is True, "incomplete_board")
    _check(_uuid(board["uuid"]) == _uuid(b.gpu_uuid), "physical_device")
    _check(board["clock_domain"] == b.clock_domain, "clock_domain")
    total, used, free = (_uint(board[name]) for name in ("total_bytes", "used_bytes", "free_bytes"))
    seen = set()
    own = None
    proc_sum = 0
    for row in board["processes"]:
        pid = _uint(row["host_pid"])
        _check(pid > 0 and pid not in seen, "duplicate_process")
        seen.add(pid)
        size = _uint(row["used_bytes"])
        proc_sum += size
        if pid == b.host_pid:
            _check(_uint(row["start_ticks"]) == b.start_ticks
                   and _uint(row["local_pid"]) == b.local_pid, "process_identity")
            own = size
    _check(own is not None, "missing_process")
    return _values(stats, total, used, free, own, proc_sum)


def _values(stats, total, used, free, own, proc_sum):
    _check(0 < used <= total - free and stats["reserved_peak"] <= total, "board_accounting")
    reserved = stats["reserved"]
    _check(reserved <= own <= proc_sum <= used, "inconsistent_accounting")
    return dict(stats, reserved_not_allocated=reserved - stats["allocated"],
                pid_used=own, pid_outside_reserved=own - reserved,
                gpu_used=used, gpu_outside_reserved=used - reserved,
                other_gpu_used=used - own, process_sum=proc_sum,
                other_processes=proc_sum - own, used_unattributed=used - proc_sum,
                total=total, free=free, outside_used_and_free=total - used - free)


def _validated_values(point):
    """Recheck saved points before export, summation or a plateau decision."""
    _validate(point._binding)
    _check(_uint(point._begin) <= _uint(point._end)
           and _uint(point._reset_wave) <= _uint(point._wave)
           and type(point._phase) is str and point._phase in _PHASES, "invalid_point")
    values = dict(point._values)
    _check(len(point._values) == len(values), "duplicate_field")
    for v in values.values():
        _uint(v)
    stats = _worker_values(tuple((k, values[k]) for k in _COUNTERS))
    expected = _values(stats, values["total"], values["gpu_used"], values["free"],
                       values["pid_used"], values["process_sum"])
    _check(values == expected, "inconsistent_point")
    return values


class Probe:
    def __init__(self, binding, cuda, read_board, rank, *, max_span_ns,
                 clock=time.monotonic_ns, getpid=os.getpid):
        self.b = binding
        self.cuda = cuda
        self.read_board = read_board
        self.rank = rank
        self.clock = clock
        self.getpid = getpid
        self.max_span_ns = max_span_ns
        self.wave = 0
        self._reset_wave = 0  # Before an explicit reset, peak history is unverified.
        self._reset_unknown = False

    def _identity(self):
        b, c = self.b, self.cuda
        _validate(b)
        _check(_uint(self.getpid()) == b.local_pid and _uint(self.rank()) == b.rank, "worker")
        _check(c.is_initialized() is True, "uninitialized")
        _check(_uint(c.current_device()) == b.device, "device")
        _check(_uuid(c.get_device_properties(b.device).uuid) == _uuid(b.gpu_uuid),
               "physical_device")
        backend = getattr(c, "get_allocator_backend", None)
        if backend is None:
            backend = c.memory.get_allocator_backend
        _check(backend() == "native", "unsupported_allocator")

    def _sample(self, phase):
        _check(type(phase) is str and phase in _PHASES, "phase")
        _check(_uint(self.max_span_ns) > 0, "duration")
        t0 = _uint(self.clock())
        self._identity()
        a = _stats(self.cuda, self.b.device)
        left = _uint(self.clock())
        board = self.read_board(self.b.gpu_uuid)
        right = _uint(self.clock())
        b = _stats(self.cuda, self.b.device)
        self._identity()
        end = _uint(self.clock())
        _check(t0 <= left <= _uint(board["sample_ns"]) <= right <= end
               and end - t0 <= self.max_span_ns, "stale")
        _check(a == b, "allocator_changed")
        values = _account(self.b, board, a)
        return Point(self.b, self.wave, phase, t0, end, tuple(values.items()), self._reset_wave)

    def sample(self, phase):
        """Passive, no synchronization, no allocator cleanup or reset."""
        try:
            _check(not self._reset_unknown, "reset_uncertain")
            return self._sample(phase)
        except _Rejected as exc:
            return _unknown(exc.args[0])
        except Exception:
            return _unknown("source_unavailable")

    def mark_wave(self, wave):
        """Tag a new passive observation wave without changing allocator state."""
        try:
            _check(_uint(wave) > self.wave, "wave_order")
            _check(not self._reset_unknown, "reset_uncertain")
            self.wave = wave
            return self.sample("baseline")
        except _Rejected as exc:
            return _unknown(exc.args[0])

    def begin_wave(self, wave, *, isolated=False, drained=False):
        """Explicit opt-in only after the previous wave's peaks have been saved."""
        try:
            _check(isolated is True and drained is True, "isolation_required")
            _check(_uint(wave) > self.wave, "wave_order")
            before = dict(self._sample("baseline")._values)
            self.wave = wave
            self._reset_unknown = True
            self.cuda.reset_peak_memory_stats(self.b.device)
            self._reset_wave = wave
            point = self._sample("baseline")
            after = dict(point._values)
            _check(all(before[k] == after[k] == after[k + "_peak"] for k in _FIELDS),
                   "reset_unconfirmed")
            self._reset_unknown = False
            return point
        except _Rejected as exc:
            return _unknown(exc.args[0])
        except Exception:
            return _unknown("reset_uncertain" if self._reset_unknown else "source_unavailable")


def _cohort(plan, points, wave, phase, max_span_ns):
    _check(len(plan) == len(points) == 4 and type(phase) is str and phase in _PHASES, "cohort")
    _uint(wave)
    for b in plan:
        _validate(b)
    _check({x.rank for x in plan} == set(range(4)) and len({x.host_pid for x in plan}) == 4
           and len({_uuid(x.gpu_uuid) for x in plan}) == 4, "duplicate_binding")
    _check(len({x.clock_domain for x in plan}) == 1, "clock_domain")
    _check(all(type(p) is Point and not p._error and p._wave == wave and p._phase == phase
               for p in points) and {p._binding for p in points} == set(plan)
           and len({p._reset_wave for p in points}) == 1, "mixed_cohort")
    for point in points:
        _validated_values(point)
    first = min(p._begin for p in points)
    last = max(p._end for p in points)
    _check(0 < _uint(max_span_ns) and last - first <= max_span_ns, "cohort_skew")
    return sorted(points, key=lambda p: p._binding.rank), first, last


def aggregate(plan, points, *, wave, phase, begin_ns, end_ns, max_span_ns):
    """Report simultaneous-within-tolerance currents and separate sums of local peaks."""
    try:
        rows, first, last = _cohort(plan, points, wave, phase, max_span_ns)
        _check(_uint(begin_ns) <= first <= last <= _uint(end_ns), "outside_window")
        values = [dict(p._values) for p in rows]
        totals = {k: sum(row[k] for row in values) for k in values[0]}
        return dict(ok=True, wave=wave, phase=phase, span_ns=last - first,
                    reset_wave=rows[0]._reset_wave or None,
                    workers=[r.public() for r in rows], min_free_bytes=min(v["free"] for v in values),
                    bytes={k: v for k, v in totals.items() if not k.endswith("_peak")},
                    sum_of_worker_peaks_bytes={k: v for k, v in totals.items() if k.endswith("_peak")})
    except _Rejected as exc:
        return _bad(exc.args[0])
    except Exception:
        return _bad("invalid_cohort")


def plateau(plan, batches, *, max_span_ns, tolerance_bytes, matched_idle=False):
    """At least three comparable post-wave idle cohorts, in increasing wave order."""
    try:
        _check(matched_idle is True and len(batches) >= 3, "unmatched_idle")
        tol = _uint(tolerance_bytes)
        history = [[] for _ in range(4)]
        last_wave = last_end = 0
        for batch in batches:
            wave = batch[0]._wave
            points, begin, end = _cohort(plan, batch, wave, "idle", max_span_ns)
            _check(wave > last_wave and begin > last_end, "wave_order")
            for h, p in zip(history, points):
                h.append(dict(p._values))
            last_wave, last_end = wave, end
        rows = []
        for rank, h in enumerate(history):
            _check(len({x["total"] for x in h}) == 1, "capacity_changed")
            ranges = {}
            for key in _TREND:
                series = [x[key] for x in h]
                ranges[key] = max(series) - min(series)
            rows.append(dict(rank=rank, range_bytes=ranges,
                             min_free_bytes=min(x["free"] for x in h),
                             within_tolerance=max(ranges.values()) <= tol))
        return dict(ok=True, n=len(batches), tolerance_bytes=tol, workers=rows,
                    within_tolerance=all(r["within_tolerance"] for r in rows))
    except _Rejected as exc:
        return _bad(exc.args[0])
    except Exception:
        return _bad("invalid_cohort")
