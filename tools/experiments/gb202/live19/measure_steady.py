"""Bound four-card speed on the first shared minute after ten seconds.

Call only on a successful, independently replayed archive. The inputs are
the verified worker report and the matching parsed NPROG1 rows by rank.
All timestamps below are on the workers' monotonic clock.
"""

from fractions import Fraction

if __package__:
    from .counter_bounds import common_window, counter_bounds
    from .group_rate import _HASHES_PER_TILE
    from .steady_rows import steady_rows
else:
    from counter_bounds import common_window, counter_bounds
    from group_rate import _HASHES_PER_TILE
    from steady_rows import steady_rows


SECOND = 10**9
RANKS = ("0", "1", "2", "3")


def measure_steady(report, progress):
    if (report.get("finished") is not True or report["devices"] != [0, 1, 2, 3]
            or set(progress) != set(RANKS)):
        raise ValueError("expected one complete four-card run")
    phases = report["phases"]
    if [p["name"] for p in phases] != ["cold", "warmup", "warm_hold", "resume", "final"]:
        raise ValueError("unexpected phases")
    warm, hold = phases[1:3]
    end = warm["last_ns"]
    if end > hold["request_in_ns"]:
        raise ValueError("warmup overlaps demand")

    samples, runs = {}, {}
    for key in RANKS:
        first = warm["workers"][key]["first_done_ns"]
        count = hold["workers"][key]["ack_tiles"]
        rows = steady_rows(progress[key], first, end, count)
        stamps = [first, *(t for t, _ in rows), end]
        if max(b - a for a, b in zip(stamps, stamps[1:])) > 200_000_000:
            raise ValueError("incomplete progress coverage")
        samples[key] = rows
        runs[key] = [(first, end)]

    window = common_window(runs, 10 * SECOND, 60 * SECOND)
    if window is None:
        return None
    start, stop = window
    by_rank = {key: counter_bounds(rows, start, stop, read_before_stamp=True)
               for key, rows in samples.items()}
    # A full-duty marker alone is not work. The counter load occurs between
    # successive stamps, so use only reads wholly inside the shared warmup.
    for key, rows in samples.items():
        warm_counts = [count for (prev, _), (stamp, count) in zip(rows, rows[1:])
                       if start - 10 * SECOND < prev and stamp < start]
        if len(warm_counts) < 2 or warm_counts[-1] <= warm_counts[0]:
            raise ValueError(f"unproven warmup work on rank {key}")
        if by_rank[key][0] <= 0:
            raise ValueError(f"unproven steady work on rank {key}")
    tiles = tuple(map(sum, zip(*by_rank.values())))
    rates = tuple(Fraction(t * _HASHES_PER_TILE * SECOND, stop - start) for t in tiles)
    return dict(start_ns=start, end_ns=stop, by_rank_tiles=by_rank,
                total_tiles=tiles, total_hps=rates)
