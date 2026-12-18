"""Детерминированная имитация одной передачи. Все часы и свидетельства синтетические."""

import hashlib
import json
from dataclasses import asdict, dataclass

SERIES = "auto-pair2"
SHAPES = ("1536x5120", "1536x6016", "3072x6016", "1536x5888", "1536x6144")
TRANSFER, COOLING, STABLE, RETURN = 60_000, 5_000, 1_000, 150_000
SLICE, INNER, EXIT_BY, WATCHDOG = 10_000, 6_000, 7_500, 2_000
GAP, COOL_GAP = 850, 250
EMPTY = (None,) * 4


def positive(x):
    return type(x) is int and x > 0


@dataclass(frozen=True)
class Process:
    pid: int
    birth: int

    def valid(self):
        return positive(self.pid) and positive(self.birth)


@dataclass(frozen=True)
class Lease:
    issue: int
    previous: int
    previous_closed: bool
    boot: int
    invocation: int
    runtime: int
    generation: int
    stock: Process
    series: str = SERIES
    shape: str = SHAPES[0]


@dataclass(frozen=True)
class Grant:
    """Внешняя сверка GRANT и назначения единственной команды до пуска."""

    issue: int
    shape: str
    device: int
    pairs: int
    reps: int
    timeout_ms: int


@dataclass(frozen=True)
class Frame:
    """Один целостный снимок ВМ. extra — дополнительные процессы сверх четырёх TP."""

    seq: int
    ms: int
    issue: int
    boot: int
    invocation: int
    runtime: int
    generation: int
    state: str  # stock, stopping, held, released
    holder: int  # номер владельца удержания, 0 при отсутствии удержания
    extra: tuple
    temperature: tuple
    free: tuple
    therm: tuple  # четыре маски теплового замедления NVML
    watchdog_ms: int  # подтверждённый независимый предел остановки
    consent: bool  # независимо проверенное согласование этой выдачи
    recovery_armed: bool  # защита ВМ и путь автоотзыва заранее проверены
    c_intact: bool  # C, TP4, авторизация, профили, доступ
    guard_ok: bool  # все защиты, NVML, питание, окружение, apt и исключение гонок
    ingress_known: bool  # непрерывное покрытие всех входов, очереди дочитаны
    demand: bool
    identity_ok: bool  # pidfd, birth, UID, группа, бинарник, привязка физических GPU
    group_empty: bool  # нет процессов пробы, включая дочерние и ограниченный UID
    stock_gone: bool
    kind: str = "sample"  # arm, begin, sample, launch, finish, revoke
    worker: Process | None = None
    exited: Process | None = None
    sealed: bool = False  # барьер от позднего запуска и однозначный итог команды hold
    never_started: bool = False
    rc: int | None = None
    verified: bool = False  # проверка результата выполняется вне этой модели
    launch_record: Process | None = (
        None  # независимая запись создания, привязанная к выдаче
    )
    release_confirmed: bool = (
        False  # новое поколение связано с единственным снятием удержания
    )
    series: str = SERIES
    preflight: bool = False  # полная свежая проверка на границе hold и launch
    grant: Grant | None = None
    grant_in_progress: bool = False  # при оформлении GRANT наблюдение продолжается
    result_shape: str | None = None
    timed_out: bool = False


@dataclass
class LaunchHistory:
    stock: Process
    worker: Process | None = None
    identity: Process | None = None
    activity: bool = False
    no_launch: bool = False
    conflict: bool = False

    def _remember(self, process):
        # A conflicting identity invalidates the history in either arrival order.
        if (
            type(process) is not Process
            or not process.valid()
            or process.pid == self.stock.pid
            or process.birth <= self.stock.birth
            or (self.identity is not None and process != self.identity)
        ):
            self.conflict = True
        else:
            self.identity = process

    def observe(self, frame: Frame, *, issued: bool, trusted: bool, returning: bool):
        """Keep contradictions across incomplete frames of this handoff.

        Only the current holder's complete observations may identify a worker
        for a subsequent exit check. A sealed exit can contradict an identity
        but cannot establish a launch by itself.
        """
        saved = frame.launch_record
        seen = frame.worker
        occupied = frame.group_empty is False
        if (
            saved is not None
            or seen is not None
            or frame.exited is not None
            or occupied
        ):
            self.activity = True
            if not issued:
                self.conflict = True
        if frame.sealed is True:
            if frame.never_started is True:
                self.no_launch = True
            if frame.exited is not None:
                self._remember(frame.exited)
        if saved is not None:
            self._remember(saved)
        if self.no_launch and self.activity:
            self.conflict = True

        # A repeated record for the same, already exited process is compatible.
        if returning and (
            seen is not None
            or occupied
            or (frame.exited is not None and frame.exited != self.worker)
        ):
            self.conflict = True
        if not trusted or self.conflict:
            return

        # A disputed PID in a single sample revokes the probe. Two distinct
        # workers confirmed on the device cannot share one exit receipt.
        if (
            seen is not None
            and occupied
            and (self.worker is None or frame.extra == (seen, None, None, None))
        ):
            self._remember(seen)
            if not self.conflict:
                self.worker = seen
        if saved is not None and not self.conflict:
            self.worker = saved


@dataclass(frozen=True)
class Event:
    series: str
    issue: int
    index: int
    ms: int
    source: int  # номер входного снимка, 0 для внутренних сроков ВМ
    name: str
    reason: str
    deadline_ms: int
    evidence: str  # привязка к исходному снимку либо к выдаче


def digest(item):
    return hashlib.sha256(
        json.dumps(
            asdict(item), sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()


def simulate(key: Lease, frames) -> tuple[Event, ...]:
    """Закрытый сценарий. Конец входа имитирует тишину вплоть до всех сроков ВМ."""
    if not (
        key.series == SERIES
        and key.shape in SHAPES
        and type(key.previous) is int
        and key.previous >= 0
        and key.previous_closed is True
        and key.issue == key.previous + 1
        and all(
            map(
                positive,
                (key.issue, key.boot, key.invocation, key.runtime, key.generation),
            )
        )
        and type(key.stock) is Process
        and key.stock.valid()
    ):
        raise ValueError("Недопустимая выдача")
    log = []
    phase = "new"
    cutoff = cool_end = slice_end = recovery_end = heartbeat = None
    cool_since = watchdog_due = None
    observations = 0
    departed = set()
    seen_held = False
    history = LaunchHistory(key.stock)
    last_ms = -1
    last_seq = 0
    waiting = False
    context_gone = False
    evidence = digest(key)

    def emit(at, name, reason="", due=0, frame=None):
        log.append(
            Event(
                SERIES,
                key.issue,
                len(log) + 1,
                at,
                frame.seq if frame else 0,
                name,
                reason,
                due,
                evidence,
            )
        )

    def revoke(at, reason, frame=None):
        nonlocal phase, recovery_end, waiting, watchdog_due
        if phase in ("drain", "return", "done"):
            return
        if phase in ("new", "armed"):
            emit(at, "declined", reason, frame=frame)
            phase = "done"
            return
        waiting = True
        if phase == "running" and reason != "completed":
            watchdog_due = at + WATCHDOG
        recovery_end = at + RETURN
        phase = "drain"
        emit(at, "revoke", reason, recovery_end, frame)

    def advance(now):
        nonlocal phase, waiting, watchdog_due
        if phase in ("new", "done"):
            return
        if phase not in ("drain", "return"):
            due = [(cutoff, "transfer"), (heartbeat, "observation")]
            # Включительные границы. Снимок ровно на границе ещё допустим.
            if phase in ("stopping", "cool") and now > cool_end:
                due.append((cool_end, "cooling"))
            if phase == "ready" and now > cutoff - SLICE:
                due.append((cutoff - SLICE, "no_slice_budget"))
            if phase == "running":
                due.append((slice_end - SLICE + EXIT_BY, "slice"))
            at, why = min(due)
            if now >= at:
                revoke(at, why)
        if phase == "drain" and waiting:
            hard = min(cutoff, slice_end or cutoff)
            if watchdog_due is not None and now >= watchdog_due:
                emit(watchdog_due, "watchdog_due", "exit_unconfirmed", hard)
                watchdog_due = None
            if now >= hard:
                emit(hard, "clearance_unproven", "physical_deadline")
                waiting = False
        if phase in ("drain", "return") and now >= recovery_end:
            emit(recovery_end, "unresolved", phase)
            phase = "done"

    for f in frames:
        if phase == "done":
            raise ValueError("Событие после терминальной записи")
        if (
            type(f) is not Frame
            or type(f.ms) is not int
            or f.ms <= last_ms
            or not positive(f.seq)
        ):
            raise ValueError("Нарушена шкала времени или структура снимка")
        advance(f.ms)
        if phase == "done":
            break
        evidence = hashlib.sha256((evidence + digest(f)).encode()).hexdigest()
        aligned = (
            f.series == SERIES
            and all(
                type(x) is int
                for x in (
                    f.issue,
                    f.boot,
                    f.invocation,
                    f.runtime,
                    f.generation,
                    f.holder,
                )
            )
            and (f.issue, f.boot, f.invocation, f.runtime)
            == (key.issue, key.boot, key.invocation, key.runtime)
        )
        complete = (
            all(
                x is True
                for x in (f.c_intact, f.identity_ok, f.guard_ok, f.recovery_armed)
            )
            and type(f.watchdog_ms) is int
            and f.watchdog_ms == WATCHDOG
            and type(f.therm) is tuple
            and len(f.therm) == 4
            and all(type(v) is int and v == 0 for v in f.therm)
            and all(
                p is None or (type(p) is Process and p.valid())
                for p in (f.worker, f.exited, f.launch_record)
            )
            and all(type(x) is bool for x in (f.group_empty, f.stock_gone))
            and type(f.extra) is tuple
            and len(f.extra) == 4
            and all(p is None or (type(p) is Process and p.valid()) for p in f.extra)
            and all(
                type(v) is tuple and len(v) == 4 and all(map(positive, v))
                for v in (f.temperature, f.free)
            )
        )
        ordered = f.seq == last_seq + 1
        last_ms, last_seq = f.ms, max(last_seq, f.seq)
        owned = (
            f.holder == key.issue
            and f.generation == key.generation
            and f.state == "held"
            and f.stock_gone
        )
        # Bind independent evidence before skipping a partial or hot frame.
        previous = history.worker
        # The confirmation of stock service carries a later generation.
        if aligned and (
            f.generation == key.generation
            or (phase == "return" and f.generation > key.generation)
        ):
            history.observe(
                f,
                issued=slice_end is not None,
                trusted=complete and ordered and owned,
                returning=phase == "return",
            )
        worker = history.worker
        if history.conflict:
            if phase in ("drain", "return"):
                emit(f.ms, "blocked", "launch_conflict", frame=f)
            else:
                revoke(f.ms, "launch_conflict", f)
            continue
        if not (aligned and complete and ordered):
            if phase in ("drain", "return"):
                emit(f.ms, "blocked", "scope_or_observation", frame=f)
            else:
                revoke(f.ms, "scope_or_observation", f)
            continue

        if phase in ("drain", "return") and (
            max(f.temperature) >= 92 or min(f.free) < 512
        ):
            emit(f.ms, "blocked", "board_limits", frame=f)
            continue
        empty = f.extra == EMPTY and f.group_empty and f.worker is None
        if owned:
            seen_held = True
        # A creation record may aid cleanup, never replace a missing live observation.
        mismatch = f.launch_record is not None and (
            phase != "running"
            or f.launch_record != (previous or f.worker)
            or (f.group_empty and previous is None)
        )
        if phase == "drain":
            exited = (
                worker is not None and f.exited == worker and f.never_started is False
            )
            no_start = (
                history.no_launch and not history.activity and f.never_started is True
            )
            if (
                f.sealed is not True
                or not empty
                or not (exited or no_start)
                or not owned
            ):
                # Удержание не установилось. Требуется независимое подтверждение закрытия.
                if (
                    not seen_held
                    and slice_end is None
                    and f.sealed is True
                    and no_start
                    and f.state == "stock"
                    and f.holder == 0
                    and not f.stock_gone
                    and f.generation == key.generation
                    and f.extra == (key.stock,) * 4
                    and f.group_empty
                    and f.worker is None
                ):
                    emit(f.ms, "unchanged", frame=f)
                    phase = "done"
                else:
                    emit(f.ms, "blocked", "ownership_or_cleanup", frame=f)
                continue
            emit(f.ms, "cleared", "exit" if exited else "no_launch", frame=f)
            emit(f.ms, "automatic_release", "owned", recovery_end, f)
            phase = "return"
            continue

        if phase == "return":
            current = f.extra[0]
            if (
                f.state == "stock"
                and f.holder == 0
                and not f.stock_gone
                and f.group_empty
                and f.worker is None
                and f.sealed is True
                and f.release_confirmed is True
                and f.generation > key.generation
                and current
                and current != worker
                and current.pid != key.stock.pid
                and current.birth > key.stock.birth
                and f.extra == (current,) * 4
            ):
                emit(f.ms, "restored", "stock_tp4", frame=f)
                phase = "done"
            else:
                emit(f.ms, "pending", "stock_unconfirmed", recovery_end, f)
            continue

        heartbeat = f.ms + (COOL_GAP + 1 if phase in ("cool", "ready") else GAP)
        cold = max(f.temperature) <= 75 and min(f.free) >= 4096
        if history.no_launch:
            revoke(f.ms, "sealed_no_launch", f)
        elif mismatch:
            revoke(f.ms, "launch_conflict", f)
        elif f.demand is not False or f.ingress_known is not True:
            revoke(f.ms, "demand_or_unknown", f)
        elif (
            f.consent is not True
            or f.kind == "revoke"
            or f.generation != key.generation
            or f.timed_out is not False
            or (f.grant is not None and f.kind != "launch")
            or max(f.temperature) >= 92
            or min(f.free) < 512
        ):
            revoke(f.ms, "revoked_or_unsafe", f)
        elif phase in ("new", "armed"):
            kinds = ("arm", "begin") if phase == "new" else ("sample", "begin")
            if not (
                f.kind in kinds
                and f.state == "stock"
                and f.holder == 0
                and not f.stock_gone
                and f.extra == (key.stock,) * 4
                and f.group_empty
                and f.worker is None
                and max(f.temperature) <= 90
                and f.exited is None
                and (f.kind != "begin" or f.preflight is True)
            ):
                revoke(f.ms, "admission", f)
                continue
            if phase == "new":
                cutoff = f.ms + TRANSFER
                emit(f.ms, "armed", "vm", cutoff, f)
                phase = "armed"
            if f.kind != "begin":
                continue
            if f.ms + COOLING + SLICE > cutoff:
                revoke(f.ms, "insufficient_budget", f)
                continue
            cool_end = f.ms + COOLING
            emit(f.ms, "hold_intent", "clean", cool_end, f)
            phase = "stopping"
        elif phase == "stopping":
            for i, p in enumerate(f.extra):
                if p is None:
                    departed.add(i)
                elif p != key.stock or i in departed:
                    revoke(f.ms, "stock_reappeared", f)
                    break
            if phase == "drain":
                continue
            if (
                f.kind != "sample"
                or not f.group_empty
                or f.worker is not None
                or f.holder != key.issue
                or f.state not in ("stopping", "held")
                or (f.stock_gone and f.extra != EMPTY)
            ):
                revoke(f.ms, "transition", f)
            elif f.state == "held":
                seen_held = True
                if not (owned and empty and min(f.free) >= 2048):
                    revoke(f.ms, "hold_unconfirmed", f)
                    continue
                heartbeat = f.ms + COOL_GAP + 1
                cool_since = f.ms if cold else None
                emit(f.ms, "cooling", "stock_gone", cool_end, f)
                phase = "cool"
        elif not owned or min(f.free) < 2048:
            revoke(f.ms, "lost_hold_or_vram", f)
        elif phase == "cool":
            if not empty or f.kind != "sample" or f.exited is not None:
                revoke(f.ms, "unexpected_activity", f)
            elif not cold:
                cool_since = None
            elif cool_since is None:
                cool_since = f.ms
            elif f.ms - cool_since >= STABLE:
                emit(f.ms, "ready", "stable_all_boards", cutoff - SLICE, f)
                phase = "ready"
        elif phase == "ready":
            if (
                not empty
                or not cold
                or f.exited is not None
                or f.kind not in ("sample", "launch")
            ):
                revoke(f.ms, "lost_readiness", f)
            elif f.kind == "sample" and f.grant_in_progress is not True:
                revoke(f.ms, "idle_hold", f)
            elif f.kind == "launch":
                expected = Grant(key.issue, key.shape, 0, 10, 16, INNER)
                if (
                    f.preflight is not True
                    or f.grant_in_progress is not False
                    or f.sealed is not False
                    or f.never_started is not False
                    or type(f.grant) is not Grant
                    or digest(f.grant) != digest(expected)
                    or f.ms + SLICE > cutoff
                ):
                    revoke(f.ms, "unsafe_launch", f)
                    continue
                slice_end = f.ms + SLICE
                heartbeat = f.ms + GAP
                emit(f.ms, "grant_gpu0", "one_slice", slice_end, f)
                phase = "running"
        elif phase == "running":
            if f.kind == "finish":
                if not (
                    worker
                    and observations >= 2
                    and empty
                    and f.exited == worker
                    and f.sealed is True
                    and f.never_started is False
                    and type(f.rc) is int
                    and f.rc == 0
                    and f.verified is True
                    and f.result_shape == key.shape
                ):
                    revoke(f.ms, "incomplete", f)
                    continue
                emit(f.ms, "candidate", "external_verification", frame=f)
                revoke(f.ms, "completed", f)
            elif f.kind != "sample":
                revoke(f.ms, "unexpected_event", f)
            elif empty and (
                (worker is None and f.exited is None) or (worker and f.exited == worker)
            ):
                context_gone = bool(worker)
            elif (
                not worker
                or f.worker != worker
                or f.group_empty
                or f.exited is not None
            ):
                revoke(f.ms, "worker_identity", f)
            elif f.extra == EMPTY:
                context_gone = observations > 0
            elif context_gone or f.extra != (worker, None, None, None):
                revoke(f.ms, "unexpected_context", f)
            else:
                observations += 1
                emit(f.ms, "worker_seen", "gpu0", slice_end, f)
    if phase == "new":
        raise ValueError("Нет снимка допуска")
    advance(float("inf"))
    return tuple(log)


def verify(key, frames, events):
    """Точное воспроизведение. Для достоверности нужен независимый эталон входа."""
    expected = simulate(key, frames)
    events = tuple(events)
    return len(events) == len(expected) and all(
        type(row) is Event and digest(row) == digest(reference)
        for row, reference in zip(events, expected)
    )
