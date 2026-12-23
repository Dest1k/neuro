"""Aggregate confirmed multi-GPU work over a shared lifetime."""
from fractions import Fraction

_HASHES_PER_TILE = 524288
_NS_PER_SECOND = 1_000_000_000
_FIELDS = frozenset(("root", "tiles", "start_ns", "end_ns", "active_ns"))


def group_rate(ranks, rows):
    if type(ranks) is not tuple or ranks not in (
            ("0",), ("0", "1"), ("0", "1", "2", "3")):
        raise ValueError("unsupported ranks")
    if (type(rows) is not dict or len(rows) != len(ranks)
            or any(rank not in rows for rank in ranks)):
        raise ValueError("rows must match ranks")

    roots = set()
    tiles = 0
    active_device_ns = 0
    active_hps = Fraction(0, 1)
    starts = []
    ends = []

    for rank in ranks:
        row = rows[rank]
        if type(row) is not dict or set(row) != _FIELDS:
            raise ValueError("invalid row")

        root = row["root"]
        row_tiles = row["tiles"]
        start_ns = row["start_ns"]
        end_ns = row["end_ns"]
        active_ns = row["active_ns"]

        if type(root) is not str or not root or root in roots:
            raise ValueError("invalid root")
        roots.add(root)
        if type(row_tiles) is not int or row_tiles < 0:
            raise ValueError("invalid tiles")
        if (type(start_ns) is not int or type(end_ns) is not int
                or type(active_ns) is not int):
            raise ValueError("invalid timing")
        if not (0 <= start_ns < end_ns):
            raise ValueError("invalid lifetime")
        if not (0 < active_ns <= end_ns - start_ns):
            raise ValueError("invalid active time")

        tiles += row_tiles
        active_device_ns += active_ns
        active_hps += Fraction(
            row_tiles * _HASHES_PER_TILE * _NS_PER_SECOND, active_ns)
        starts.append(start_ns)
        ends.append(end_ns)

    first_start = min(starts)
    last_end = max(ends)
    if max(starts) >= min(ends):
        raise ValueError("intervals have no common lifetime")
    elapsed_ns = last_end - first_start

    return {
        "tiles": tiles,
        "elapsed_ns": elapsed_ns,
        "active_device_ns": active_device_ns,
        "active_hps": active_hps,
        "elapsed_hps": Fraction(
            tiles * _HASHES_PER_TILE * _NS_PER_SECOND, elapsed_ns),
    }
