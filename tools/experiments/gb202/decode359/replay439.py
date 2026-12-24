# SPDX-License-Identifier: MIT
"""Replay several decode intervals while parsing each card's log once."""
from tools.experiments.gb202.decode359 import overlap359, windows436
from tools.experiments.gb202.decode359.index440 import SampleIndex


def _parse_card(card, begin, finish, grid):
    total = card["classified_tiles"]
    overlap359._check(
        type(total) is int and total >= 0 and total % grid == 0)
    output, commands = card["output"], card["commands"]
    overlap359._check(
        type(output) is bytes and type(commands) is dict and commands)
    overlap359._check(type(card["generation"]) is str)

    previous, previous_seq = begin, None
    for seq, (a, b, duty) in commands.items():
        overlap359._check(
            all(type(x) is int for x in (seq, a, b, duty)) and seq > 0
            and (previous_seq is None or seq == previous_seq + 1)
            and previous <= a <= b <= finish and 0 <= duty <= 1000)
        previous, previous_seq = b, seq

    events, counts = overlap359._record_bytes(
        output, commands,
        generation=card["generation"],
        shutdown_ns=card.get("shutdown_ns"),
    )

    samples = []
    closures = []
    opening = first = None
    for line in output.splitlines(keepends=True):
        if line.startswith(b"NPROG1 "):
            overlap359._check(line.endswith(b"\n"))
            stamp, tiles, duty = map(int, line.split()[1:])
            overlap359._check(-2 <= duty <= 1000)
        elif b"NRESUME" in line:
            seq = int(line.split()[1])
            overlap359._check(events[seq][0] <= finish)
            if opening is not None and first is None:
                first = events[seq]
            continue
        elif b"NDRAIN" in line:
            seq = int(line.split()[1])
            if seq not in events:
                continue
            _, admitted, _, done, stamp = events[seq]
            overlap359._check(stamp <= finish)
            tiles = counts[seq]
            if opening is not None:
                delta = tiles - opening
                overlap359._check(not delta or first is not None)
                if first is not None:
                    first_done, first_admit, _ = first
                    overlap359._check(done >= first_done)
                    if done == first_done and admitted == first_admit:
                        overlap359._check(delta <= grid)
                    closures.append((first_admit, done, delta))
            opening, first = tiles, None
        else:
            continue
        overlap359._check(
            0 <= stamp < 2**63 and 0 <= tiles <= total and
            tiles % grid == 0)
        overlap359._check(
            not samples or
            (stamp > samples[-1][0] and tiles >= samples[-1][1]))
        samples.append((stamp, tiles))

    return {
        "total": total,
        "samples": samples,
        "opening": opening,
        "closures": closures,
    }


def _prepare(cards, begin, finish, clock_id, tiles_per_attempt):
    overlap359._check(
        type(cards) is dict and len(cards) in (1, 2, 4)
        and set(cards) == {str(i) for i in range(len(cards))})
    devices, generations, states = set(), set(), {}
    for rank, card in cards.items():
        overlap359._check(
            card["clock_id"] == clock_id and type(card["uuid"]) is str)
        device = overlap359.UUID(card["uuid"].removeprefix("GPU-"))
        overlap359._check(
            device.int and device not in devices
            and card["generation"] not in generations)
        devices.add(device)
        generations.add(card["generation"])
        states[rank] = _parse_card(
            card, begin, finish, tiles_per_attempt)
    return states


def combine(cards, *, intervals, elapsed_ns, clock_id, tiles_per_attempt):
    parsed = None

    def summarize(cards, *, decode_ns, elapsed_ns, clock_id,
                  tiles_per_attempt):
        start, end = overlap359._interval(decode_ns)
        begin, finish = overlap359._interval(elapsed_ns)
        overlap359._check(
            begin <= start < end <= finish and type(clock_id) is str
            and clock_id.strip())
        overlap359._check(
            type(tiles_per_attempt) is int and tiles_per_attempt > 0)

        nonlocal parsed
        if parsed is None:
            parsed = _prepare(
                cards, begin, finish, clock_id, tiles_per_attempt)

        ranks = {}
        for rank, state in parsed.items():
            closed = None
            for first_admit, done, delta in state["closures"]:
                if start <= first_admit and done < end:
                    closed = (closed or 0) + delta

            samples = state["samples"]
            sampled = None
            if (state["opening"] is not None and len(samples) >= 2
                    and samples[0][0] <= start
                    and samples[-2][0] >= end and end - start > 1):
                # Short captures did not amortize index construction.
                # Index longer captures lazily on the first covered interval.
                if len(intervals) <= 2:
                    lower, _ = overlap359.counter_bounds(
                        samples, start, end - 1, read_before_stamp=True)
                else:
                    if "index" not in state:
                        state["index"] = SampleIndex(samples)
                    lower, _ = state["index"].bounds(start, end - 1)
                sampled = max(0, lower - tiles_per_attempt)

            bound = max(
                (x for x in (closed, sampled) if x is not None),
                default=None)
            ranks[rank] = dict(
                closed_tiles=closed,
                sampled_tiles_lower=sampled,
                **overlap359._rates(
                    state["total"], bound, end - start, finish - begin),
            )

        bounds = [r["decode_tiles_lower"] for r in ranks.values()]
        bound = None if None in bounds else sum(bounds)
        total = sum(r["classified_tiles"] for r in ranks.values())
        return dict(
            by_rank=ranks,
            decode_ns=end - start,
            elapsed_ns=finish - begin,
            work_on_each_gpu=all(
                x is not None and x > 0 for x in bounds),
            pool_accepted_work=None,
            kernel_overlap_ns=None,
            **overlap359._rates(
                total, bound, end - start, finish - begin),
        )

    return windows436.combine(
        cards,
        intervals=intervals,
        elapsed_ns=elapsed_ns,
        clock_id=clock_id,
        tiles_per_attempt=tiles_per_attempt,
        summarize=summarize,
    )
