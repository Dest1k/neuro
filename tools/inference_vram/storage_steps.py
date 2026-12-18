"""Falsifiable single-request model for the SM120 dense indexer.

Study one stream, one shape per slice and one independent consumer at a time.
Consecutive equal shapes can reuse the same pool. Only the logical lifetime
of a predecessor inside one call is varied. No GPU or runtime dependencies.
"""
from dataclasses import dataclass

MIB = 1 << 20
BATCH, OUTPUT = 4096, 64
WINDOWS = (32768, 65536, 131072, 262144, 524288, 1048576)
OBSERVED = (668, 3448, 1026, 520, 1032, 1036)  # C, MiB. Never used by simulate.


def align(n, step):
    return ((n + step - 1) // step) * step


@dataclass(frozen=True)
class Event:
    length: int
    part: int
    rows: int
    storage_bytes: int
    segment_mib: int
    ratio: int


def storage(rows, columns, padded=True):
    # 32 replicated index heads. block_q = 128 / 32. FP32.
    if padded:
        rows, columns = align(rows, 4), align(align(columns, 128), 256)
    return 4 * rows * columns


def segment(n):
    if n <= MIB:
        return 2 * MIB
    if n < 10 * MIB:
        return 20 * MIB
    return align(n, 2 * MIB)


def simulate(cap=512, *, retain=True, padded=True, ratio=2,
             initial=(160,), windows=WINDOWS, replay=False):
    """Simplified best fit with whole segments, no fragmentation simulation.

    initial is a tuple of already available large blocks in MiB. Each window
    is a separate cold input in one uninterrupted process. Metadata, active
    tensors in other operators, release to the driver and graph pools are
    outside this model. Optional replay adds one r=1 call trimmed to 128 rows.
    """
    # Validate exactly the waves and blocks that the model will consume.
    initial, windows = tuple(initial), tuple(windows)
    if (type(cap) is not int or cap not in (512, 256, 128, 64)
            or type(ratio) is not int or ratio not in (1, 2)
            or any(type(x) is not int or x < 10 for x in initial)
            or any(type(flag) is not bool for flag in (retain, padded, replay))
            or (replay and ratio != 2)
            or any(type(w) is not int or not OUTPUT < w <= 1048576 for w in windows)):
        raise ValueError("outside the experiment")
    pools = {False: [x * MIB for x in initial], True: []}
    by_wave = []
    for window in windows:
        events = []
        for start in range(0, window - OUTPUT, BATCH):
            end = min(start + BATCH, window - OUTPUT)
            calls = [(ratio, BATCH)]
            if replay:
                calls.append((1, 128))
            for layer_ratio, row_limit in calls:
                n = end // layer_ratio
                if not n:
                    continue
                m = min(end - start, row_limit)
                limit = (cap * MIB) // (4 * n)
                previous = None
                for part, offset in enumerate(range(0, m, limit)):
                    rows = min(limit, m - offset)
                    size = storage(rows, n, padded)
                    pool = pools[size <= MIB]
                    best = min((b for b in pool if b >= size), default=None)
                    if best is None:
                        best = segment(size)
                        events.append(Event(end, part, rows, size, best // MIB, layer_ratio))
                    else:
                        pool.remove(best)
                    if previous is not None:
                        pools[previous[0]].append(previous[1])
                    if retain:
                        previous = (size <= MIB, best)
                    else:
                        pool.append(best)
                if previous is not None:
                    pools[previous[0]].append(previous[1])
        by_wave.append(tuple(events))
    return tuple(by_wave)


def totals(waves):
    return tuple(sum(e.segment_mib for e in events) for events in waves)


if __name__ == "__main__":
    print("window_tokens observed_MiB model_MiB events(length, ratio, zero_based_part, segment_MiB)")
    for window, observed, wave in zip(WINDOWS, OBSERVED, simulate()):
        print(window, observed, totals([wave])[0],
              [(x.length, x.ratio, x.part, x.segment_mib) for x in wave])
    for cap in (512, 256, 128, 64):
        for retain in (True, False):
            values = totals(simulate(cap, retain=retain))
            print("cap", cap, "retain", retain, "growth_MiB", values, sum(values))
    for label, kwargs in [("no_padding", dict(padded=False)), ("empty", dict(initial=())),
                          ("full_ratio1", dict(ratio=1)), ("plus_replay", dict(replay=True)),
                          ("cap256_plus_replay", dict(cap=256, replay=True))]:
        values = totals(simulate(**kwargs))
        print(label, values, sum(values))
    # A full step at L=69632 requires 64 additional positions for the answer.
    for retain in (True, False):
        waves = simulate(256, retain=retain, windows=(32768, 65536, 69632 + OUTPUT))
        print("cap256 retain", retain, "growth_MiB", totals(waves), "last_wave", waves[-1])
