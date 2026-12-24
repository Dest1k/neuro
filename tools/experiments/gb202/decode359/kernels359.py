# SPDX-License-Identifier: MIT
"""Offline intersection of correlated CUDA *device execution* intervals.

The trace producer must bind GPU, rank, process/context generation and real
decode steps, and map all records onto the same monotonic clock. CPU launches,
SSE timestamps and grants are not inputs. Kernel lifetimes do not establish
simultaneous instruction issue, useful hash count or pool credit.
"""
from functools import reduce
from uuid import UUID


_RANKS = ("0", "1", "2", "3")
_IGNORE = ("padding", "copy", "memcpy", "memset", "prefill", "communication")


def _ns(n):
    return type(n) is int and 0 <= n < 2**63


def _interval(pair):
    if not (type(pair) in (tuple, list) and len(pair) == 2 and
            all(map(_ns, pair)) and pair[0] < pair[1]):
        raise ValueError("invalid device interval")
    return pair


def _union(rows, window, error):
    # Erode each kernel *before* merging streams. Two adjacent recorded
    # intervals may have a real gap after accounting for timestamp error.
    merged = []
    for a, b in rows:
        a, b = max(a + error, window[0]), min(b - error, window[1])
        if a >= b:
            continue
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
        else:
            merged.append((a, b))
    return merged


def _intersect(left, right):
    i = j = 0
    result = []
    while i < len(left) and j < len(right):
        a, b = left[i]
        c, d = right[j]
        if max(a, c) < min(b, d):
            result.append((max(a, c), min(b, d)))
        if b <= d:
            i += 1
        if d <= b:
            j += 1
    return result


def _bounds(card, clock_id, inner, outer):
    if card.get("clock_id") != clock_id:
        raise ValueError("clock")
    err, lost = card.get("error_ns"), card.get("lost")
    if not _ns(err) or not _ns(lost) or lost:
        raise ValueError("loss or unbounded clock error")
    start, end = _interval(card.get("coverage_ns"))
    if start + err > outer[0] or end - err < outer[1]:
        raise ValueError("incomplete coverage")
    contexts = {kind: card.get(kind + "_context") for kind in ("decode", "kraken")}
    if (not all(type(c) is str and c.strip() for c in contexts.values())
            or contexts["decode"] == contexts["kraken"]):
        raise ValueError("unbound context")
    rows = {"decode": [], "kraken": []}
    if type(card.get("events")) not in (tuple, list):
        raise ValueError("missing events")
    for event in card["events"]:
        if type(event) not in (list, tuple) or len(event) != 4:
            raise ValueError("invalid record")
        kind, context, a, b = event
        if kind in _IGNORE:
            continue
        if type(kind) is not str or kind not in contexts or context != contexts[kind]:
            raise ValueError("unattributed kernel")
        rows[kind].append(_interval((a, b)))
    for stream in rows.values():
        stream.sort()
    return tuple(_intersect(_union(rows["decode"], window, error),
                            _union(rows["kraken"], window, error))
                 for window, error in ((inner, err), (outer, -err)))


def _result(lower, upper):
    return dict(intervals_ns=lower, lower_ns=sum(b - a for a, b in lower),
                upper_ns=sum(b - a for a, b in upper))


def summarize(cards, *, decode_ns, decode_error_ns, clock_id):
    """Return guaranteed half-open intervals and lower/upper duration in ns.

    decode_ns is an independent engine interval. Both decode_error_ns and
    each card's error_ns bound absolute endpoint errors including clock mapping.
    Key cards by rank string 0..3. Each card supplies uuid, clock_id, error_ns,
    lost (dropped records), coverage_ns (continuous capture for both contexts),
    decode_context and kraken_context (process-scoped IDs), and events of
    (kind, context, start_ns, end_ns). Use decode or kraken only for actual
    compute. Classify excluded activities explicitly, e.g. padding or memcpy.

    Missing evidence gives None. An explicitly empty, fully observed trace
    gives zero. The four-way result covers simultaneous overlap across TP4.
    """
    a, b = _interval(decode_ns)
    if (not _ns(decode_error_ns) or type(clock_id) is not str or not clock_id.strip()
            or type(cards) is not dict or set(cards).difference(_RANKS)):
        raise ValueError("invalid capture")
    inner = (a + decode_error_ns, b - decode_error_ns)
    outer = (max(0, a - decode_error_ns), b + decode_error_ns)
    devices, bounds, unknown = set(), [], {}
    by_rank = dict.fromkeys(_RANKS)
    for rank in _RANKS:
        card = cards.get(rank)
        if type(card) is not dict or type(card.get("uuid")) is not str:
            unknown[rank] = "missing rank or GPU"
            continue
        try:
            gpu = UUID(card["uuid"].removeprefix("GPU-"))
        except ValueError:
            gpu = None
        if not gpu or not gpu.int:
            unknown[rank] = "unknown GPU"
            continue
        if gpu in devices:
            raise ValueError("repeated GPU")
        devices.add(gpu)
        try:
            pair = _bounds(card, clock_id, inner, outer)
        except ValueError as exc:
            unknown[rank] = str(exc)
            continue
        by_rank[rank] = _result(*pair)
        bounds.append(pair)
    common = None if unknown else _result(*(reduce(_intersect, group) for group in zip(*bounds)))
    return dict(by_rank=by_rank, all_four=common, unknown=unknown)
