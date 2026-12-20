"""AUTH1. Офлайн-расчёт двух интервалов. Не является разрешением на действие."""
from dataclasses import dataclass, replace

NS = 1_000_000_000
MS = 1_000_000
TTL = 1300 * MS
BEFORE, SWITCH = 1, 2
Stamp = tuple[int, int, int]  # realtime, monotonic, boottime, нс
Scope = tuple[int, int, int, int]  # ВМ, загрузка, попытка, поколение пути Spark


@dataclass(frozen=True)
class Witness:
    scope: Scope
    start_mono: int
    start_boot: int  # simultaneous BOOTTIME anchor for both pairs
    auth1: bool
    isolated: bool
    independent_return: bool
    active: bool
    unspent: bool
    # Для второй пары только продолжение, полученное от первой.
    previous: tuple[tuple[int, int, int], ...] = ()  # nonce, n2, n3
    previous_mono: int = 0


@dataclass(frozen=True)
class Observation:
    scope: Scope
    phase: int
    index: int
    nonce: int
    prep: Stamp
    ready: Stamp
    send: Stamp
    posted: Stamp
    read: Stamp
    t4: int
    n2: int
    n3: int
    delay: int
    dispersion: int
    stratum: int
    leap: int
    version: int
    # Подтверждения внешних проверок. Отсутствие хотя бы одного закрывает расчёт.
    confirmed: frozenset[str]


REQUIRED = frozenset("name spark prep sent received length flags source header echo "
                     "kernel_stamp subsecond persisted".split())


@dataclass(frozen=True)
class Result:
    error: str
    bounds: tuple[tuple[int, int, int], ...] = ()  # lo, hi, резерв, нс
    continuation: Witness | None = None


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def integers(row, size):
    return type(row) is tuple and len(row) == size and all(type(x) is int and x > 0 for x in row)


def elapsed(start, end, limit):
    a, t, u = (y - x for x, y in zip(start, end))
    need(0 < min(a, t, u) and max(a, t, u) < limit, "возраст")
    need(abs(u - t) < MS and abs(a - t) < 3 * MS, "разрыв шкал")


def interval(r):
    need(type(r.confirmed) is frozenset and r.confirmed == REQUIRED, "подтверждения")
    need(all(integers(x, 3) for x in (r.prep, r.ready, r.send, r.posted, r.read)), "метки")
    elapsed(r.prep, r.ready, 740 * MS)
    elapsed(r.prep, r.send, 740 * MS)
    elapsed(r.send, r.posted, TTL)
    elapsed(r.send, r.read, TTL)
    need(all(x <= y and a <= b for x, y, a, b in zip(r.ready, r.send, r.posted, r.read)),
         "очерёдность")
    need(all(type(k) is int for k in (r.nonce, r.n2, r.n3, r.t4, r.delay, r.dispersion,
                                      r.stratum, r.version, r.leap)), "целые поля")
    need(0 <= r.nonce < 2**64 and 0 < r.n2 <= r.n3 < 2**64, "привязка ответа")
    need(r.version == 4 and r.leap == 0 and 1 <= r.stratum <= 14, "источник")
    need(0 <= r.delay < 2**31 and 0 <= r.dispersion < 2**32, "ошибка источника")
    z = r.send[0]
    b, v = r.posted[0] - z, r.t4 - z
    x, y = (n * NS // 2**32 - 2208988800 * NS - z for n in (r.n2, r.n3))
    need(0 < b < v <= min(460 * MS, r.read[0] - z) and 0 <= y - x <= v, "RTT")
    root = ((r.delay + 2 * r.dispersion) * NS + 131071) // 131072
    e = 3 * MS + max(125 * MS, root)
    lo, hi = y - v - e, x + 1 + e
    c, d = (x + y - b - v) // 2 - e, (x + y + 3 - v) // 2 + e
    need(0 < lo <= c <= d <= hi <= 30 * NS, "интервал AUTH1")
    return lo, hi, e


def evaluate(witness, current, phase, pair, now):
    """Проверить текущее свидетельство и вернуть только численные границы и продолжение."""
    w = witness
    try:
        need(type(w) is Witness and integers(current, 4) and integers(w.scope, 4)
             and current == w.scope, "область AUTH1")
        need(all(x is True for x in (w.auth1, w.isolated, w.independent_return,
                                     w.active, w.unspent)), "свидетельство")
        need(type(phase) is int and phase in (BEFORE, SWITCH), "этап")
        need(integers((w.start_mono, w.start_boot), 2) and type(w.previous_mono) is int
             and type(w.previous) is tuple and len(w.previous) == 2 * (phase - 1), "история")
        need((phase == BEFORE and w.previous_mono == 0) or
             (phase == SWITCH and w.start_mono < w.previous_mono < w.start_mono + 32 * NS),
             "порядок этапов")
        need(type(pair) is tuple and len(pair) == 2 and integers(now, 3), "полнота")
        events = list(w.previous)
        bounds = []
        for i, r in enumerate(pair, 1):
            need(type(r) is Observation and integers(r.scope, 4) and r.scope == current
                 and type(r.phase) is int and type(r.index) is int
                 and (r.phase, r.index) == (phase, i), "привязка измерения")
            bounds.append(interval(r))
            need(r.prep[1] >= max(w.start_mono, w.previous_mono), "старая проба")
            events.append((r.nonce, r.n2, r.n3))
        need(all(type(x) is tuple and len(x) == 3 and all(type(v) is int for v in x)
                 and 0 <= x[0] < 2**64 and 0 < x[1] <= x[2] < 2**64 for x in events), "история проб")
        need(len({x[0] for x in events}) == len(events)
             and len({x[1:] for x in events}) == len(events), "повтор")
        first, second = pair
        need(second.prep[1] - first.read[1] >= 2150 * MS, "пауза")
        need(max(x[0] for x in bounds) < min(x[1] for x in bounds), "пересечение")
        need(all(x <= y for x, y in zip(second.read, now)), "решение до чтения")
        elapsed(second.send, now, TTL)
        # A suspend can sit entirely between good probes or between the pairs.
        # Use the same origin for both phases, never reset it at SWITCH.
        for r in pair:
            for _, mono, boot in (r.prep, r.ready, r.send, r.posted, r.read, now):
                need(boot >= w.start_boot and
                     abs((boot - w.start_boot) - (mono - w.start_mono)) < MS,
                     "разрыв BOOTTIME с начала попытки")
        limit = (32 if phase == BEFORE else 88) * NS
        need(max(now[1] - w.start_mono, now[2] - w.start_boot) < limit, "срок этапа")
        nxt = replace(w, previous=tuple(events), previous_mono=now[1]) if phase == BEFORE else None
        return Result("", tuple(bounds), nxt)
    except ValueError as exc:
        return Result(str(exc))
