# SPDX-License-Identifier: MIT
"""Offline local work inside one independently established decode interval.

Use the synchronous single-issuer CUDA path, full grids and no scan_batch.
Inputs must come from the same verified capture, including the rank to GPU
binding and ledger replay excluding cancelled and duplicate work. Supply
the *inner* engine interval after accounting for timing uncertainty. A grant,
SSE delivery or reader359 callback run alone cannot establish that interval.
The host bounds do not measure simultaneous GPU kernel execution.
"""
from fractions import Fraction
from uuid import UUID

from tools.experiments.gb202.live19.counter_bounds import counter_bounds
from tools.experiments.gb202.live19.group_rate import _HASHES_PER_TILE
from tools.fleet_drain import _record_bytes


def _check(condition):
    if not condition:
        raise ValueError("inconsistent decode evidence")


def _interval(pair):
    _check(type(pair) in (tuple, list) and len(pair) == 2
           and all(type(t) is int for t in pair) and 0 <= pair[0] < pair[1] < 2**63)
    return pair


def _rank(card, start, end, begin, finish, grid):
    total = card["classified_tiles"]
    _check(type(total) is int and total >= 0 and total % grid == 0)
    output, commands = card["output"], card["commands"]
    _check(type(output) is bytes and type(commands) is dict and commands)
    _check(type(card["generation"]) is str)
    previous, previous_seq = begin, None
    for seq, (a, b, duty) in commands.items():
        _check(all(type(x) is int for x in (seq, a, b, duty)) and seq > 0
               and (previous_seq is None or seq == previous_seq + 1)
               and previous <= a <= b <= finish and 0 <= duty <= 1000)
        previous, previous_seq = b, seq
    events, counts = _record_bytes(output, commands, generation=card["generation"],
                                    shutdown_ns=card.get("shutdown_ns"))
    # NDRAIN2 and NPROG1 take the same output lock around load and timestamp.
    # Replay them in wire order, never sort away a reset or reordered write.
    samples = []
    opening = first = None
    closed = None
    for line in output.splitlines(keepends=True):
        if line.startswith(b"NPROG1 "):
            _check(line.endswith(b"\n"))
            stamp, tiles, duty = map(int, line.split()[1:])
            _check(-2 <= duty <= 1000)
        elif b"NRESUME" in line:  # same tokenization as _record_bytes
            seq = int(line.split()[1])
            _check(events[seq][0] <= finish)
            if opening is not None and first is None:
                first = events[seq]  # done, admitted, previous done
            continue
        elif b"NDRAIN" in line:
            seq = int(line.split()[1])
            if seq not in events:  # pre-spawn trim outside the measured frames
                continue
            _, admitted, _, done, stamp = events[seq]
            _check(stamp <= finish)
            tiles = counts[seq]
            if opening is not None:
                delta = tiles - opening
                _check(not delta or first is not None)
                if first is not None:
                    first_done, first_admit, _ = first
                    _check(done >= first_done)
                    if done == first_done and admitted == first_admit:
                        _check(delta <= grid)
                    # Credit only the entire enclosed span. A stale job can
                    # cancel even a completed callback before tile accounting.
                    if start <= first_admit and done < end:
                        closed = (closed or 0) + delta
            opening, first = tiles, None
        else:
            continue
        _check(0 <= stamp < 2**63 and 0 <= tiles <= total and tiles % grid == 0)
        _check(not samples or (stamp > samples[-1][0] and tiles >= samples[-1][1]))
        samples.append((stamp, tiles))

    sampled = None
    if (opening is not None and len(samples) >= 2 and samples[0][0] <= start
            and samples[-2][0] >= end and end - start > 1):
        # counter_bounds includes reads stamped at its right endpoint.
        lower, _ = counter_bounds(samples, start, end - 1, read_before_stamp=True)
        # At most one delayed publication can belong to a pre-window launch.
        sampled = max(0, lower - grid)
    # The witnesses can cover the same attempts. Never add their counts.
    bound = max((x for x in (closed, sampled) if x is not None), default=None)
    return dict(closed_tiles=closed, sampled_tiles_lower=sampled,
                **_rates(total, bound, end - start, finish - begin))


def _rates(total, bound, decode, elapsed):
    return dict(classified_tiles=total, decode_tiles_lower=bound,
                elapsed_th_s=Fraction(total * _HASHES_PER_TILE, elapsed * 1000),
                decode_th_s_lower=None if bound is None else
                Fraction(bound * _HASHES_PER_TILE, decode * 1000))


def summarize(cards, *, decode_ns, elapsed_ns, clock_id, tiles_per_attempt):
    """Use one common pair of monotonic ns endpoints for each interval.

    Key cards by rank string. Supply uuid, generation, clock_id (host/boot/
    clock domain), raw output bytes, commands from fleet_drain._commands,
    optional shutdown_ns, and classified_tiles for the entire elapsed capture
    including pauses. Missing bounds are None. Zero proves no positive lower
    bound. Neither implies that the hardware was idle.
    """
    start, end = _interval(decode_ns)
    begin, finish = _interval(elapsed_ns)
    _check(begin <= start < end <= finish and type(clock_id) is str and clock_id.strip())
    _check(type(tiles_per_attempt) is int and tiles_per_attempt > 0)
    _check(type(cards) is dict and len(cards) in (1, 2, 4)
           and set(cards) == {str(i) for i in range(len(cards))})
    devices, generations, ranks = set(), set(), {}
    for rank, card in cards.items():
        _check(card["clock_id"] == clock_id and type(card["uuid"]) is str)
        device = UUID(card["uuid"].removeprefix("GPU-"))
        _check(device.int and device not in devices and card["generation"] not in generations)
        devices.add(device)
        generations.add(card["generation"])
        ranks[rank] = _rank(card, start, end, begin, finish, tiles_per_attempt)
    bounds = [r["decode_tiles_lower"] for r in ranks.values()]
    bound = None if None in bounds else sum(bounds)
    total = sum(r["classified_tiles"] for r in ranks.values())
    return dict(by_rank=ranks, decode_ns=end - start, elapsed_ns=finish - begin,
                work_on_each_gpu=all(x is not None and x > 0 for x in bounds),
                pool_accepted_work=None, kernel_overlap_ns=None,
                **_rates(total, bound, end - start, finish - begin))
