"""Recalculate the GAPEMPTY1 Linux CPU comparison from the published relative clocks."""

import itertools
import json
from collections import namedtuple
from pathlib import Path
from statistics import median

DATA = Path(__file__).resolve().parents[3] / "docs/gb202-gap-empty-20261218/traces.txt"
KINDS = ("base", "fast", "empty")
COUNT = 26
TILES = 61440 * COUNT
POLL_NS = 3_000_000
STAGES = "start granted reserved ready submitted completed verified finished"
Snapshot = namedtuple(
    "Snapshot",
    "flush deadline read attempts cancels tiles profiles entries misses actual "
    + STAGES,
)
Call = namedtuple("Call", "index rows entry deadline prior read " + STAGES)
Drain = namedtuple("Drain", "seq seen admit submit done ack tiles")


def require(ok, label):
    if not ok:
        raise ValueError(label)


Run = namedtuple("Run", "times cancellations next_index")


def schedule():
    orders = list(itertools.permutations(KINDS))
    for block, order in enumerate(orders + orders[::-1]):
        for pos, kind in enumerate(order):
            yield "main", block, pos, kind
    for block, order in enumerate(orders):
        for mode in ("plain", "timed") if block % 2 else ("timed", "plain"):
            for pos, kind in enumerate(order):
                yield mode, block, pos, kind


def parse(stream, sequence, expected, last):
    def take(name, size):
        row = next(stream, "").split()
        require(len(row) == size + 1 and row[0] == name, "frame " + name)
        return row[1:]

    def numbers(values):
        require(
            all(v.isascii() and v.isdecimal() and len(v) <= 19 for v in values),
            "unsigned fields",
        )
        return [int(v) for v in values]

    mode, block, pos, kind = expected
    head = take("run", 7)
    require(head[:5] == [str(sequence), mode, str(block), str(pos), kind], "order")
    start, end = numbers(head[5:])
    require(last < start < end, "process overlap")
    generation = f"{sequence:032x}"
    require(take("group", 2) == [generation, str(COUNT)], "worker")
    timed = mode != "plain"
    previous = start
    wall = 0
    for seq in range(1, 5):
        lo, hi, tag, epoch, num, duty, trim = take("write", 7)
        lo, hi, epoch = numbers([lo, hi, epoch])
        require(previous <= lo <= hi < end and wall <= epoch, "write order")
        wall = epoch
        require(
            (tag, num, duty, trim)
            == ("NIF1", str(seq), "1000" if seq == 2 else "0", str(int(seq == 1))),
            "command",
        )
        if seq == 2:
            index, done, admit, prior = numbers(take("NRESUME1", 4))
            require(index == seq and prior == 0 and hi <= admit <= done, "resume")
            grant_end, first_done = hi, done
        else:
            *fields, identity = take("NDRAIN2", 8)
            d = Drain(*numbers(fields))
            require(identity == generation and d.seq == seq, "drain identity")
            done = d.done
        s = Snapshot(*numbers(take("at_flush", len(Snapshot._fields))))
        require(hi <= s.flush < end, "flush")
        previous = s.flush
        completed = COUNT if seq >= 3 else 0
        require(
            s.attempts == s.misses == completed and s.tiles == completed * 61440,
            "accounting",
        )
        require(s.entries == (0, 1, COUNT, COUNT)[seq - 1], "callbacks")
        require(s.cancels <= int(seq == 4), "cancellation count")
        if timed:
            require(s.profiles == completed and s.actual == done, "profile")
        else:
            require(s.profiles == s.read == 0 and not any(s[9:]), "absent profile")
        if seq == 2:
            grant = s
            require(done <= grant.flush, "first flush")
            continue
        read = s.deadline - POLL_NS
        require(
            hi <= read <= d.seen <= d.ack <= s.flush and d.tiles == s.tiles, "ack order"
        )
        if seq == 1:
            require(d.admit == d.submit == d.done == 0, "initial hold")
        elif seq == 3:
            hold, closing, before, after = d, s, lo, hi
            require(hi <= d.done <= read, "final computation")
            if timed:
                require(
                    d.done <= s.completed <= s.finished <= s.start <= read, "early ack"
                )
            hold_read = read
        else:
            cancel = s.cancels
            require(
                d[2:5] == hold[2:5]
                and s.completed == closing.completed
                and s.finished == closing.finished
                and s[11:15] == closing[11:15]
                and s.read == closing.read,
                "renewal",
            )
            if timed and cancel:
                require(
                    closing.start
                    <= closing.granted
                    <= closing.reserved
                    <= closing.ready
                    <= hold_read - closing.read,
                    "extra reservation",
                )
                require(closing.flush <= s.verified <= s.start <= read, "cancellation")
            elif timed:
                require(
                    closing.completed <= closing.verified <= closing.finished
                    and s.start == closing.start,
                    "settlement",
                )

    calls = []
    for i in range(COUNT):
        c = Call(*numbers(take("call", len(Call._fields))))
        require(
            (c.index, c.rows) == (i, i + 1) and grant_end <= c.entry <= before,
            "attempt",
        )
        if i:
            require(grant.flush <= c.entry and calls[-1].entry < c.entry, "entry order")
        else:
            require(admit <= c.entry <= first_done, "first entry")
        if timed:
            require(
                c.start <= c.granted <= c.reserved <= c.ready <= c.submitted <= c.entry,
                "preparation",
            )
            if i:
                require(
                    calls[-1].entry
                    <= c.prior
                    <= c.completed
                    <= c.verified
                    <= c.finished
                    <= c.start,
                    "prior attempt",
                )
                require(c.granted < calls[-1].deadline, "cache expired")
                if i == 1:
                    require(
                        c.prior == grant.actual and grant.flush <= c.finished,
                        "first completion",
                    )
            else:
                require(
                    c.prior == 0
                    and c.ready <= admit <= c.submitted
                    and grant_end <= c.granted,
                    "initial admission",
                )
                require(
                    c[6:11] == grant[10:15] and c.deadline == grant.deadline,
                    "initial snapshot",
                )
        else:
            require(not any(c[4:]), "absent stamps")
        calls.append(c)
    tail = calls[-1]
    require(hold.admit <= hold.submit <= tail.entry <= before, "last admission")
    if timed:
        require(
            tail.ready <= hold.admit <= tail.submitted <= hold.submit, "final submit"
        )
        require(
            closing.start < tail.deadline and closing.submitted == tail.submitted,
            "final cache",
        )
        if not cancel:
            require(closing[11:14] == tail[7:10], "unexpected reservation")
    require(numbers(take("ledger", 6)) == [1, 1, 1, 1, COUNT + cancel, 0], "ledger")
    require(
        numbers(take("stats", 12))
        == [
            COUNT,
            COUNT if timed else 0,
            COUNT,
            COUNT,
            cancel,
            TILES,
            0,
            0,
            0,
            0,
            0,
            0,
        ],
        "stats",
    )
    series, next_index = numbers(take("restart", 2))
    require(series == 1 and next_index == COUNT + cancel, "reopen")

    # Use each process exactly once in the block-level comparison.
    metrics = {
        "interval": median(c.entry - p.entry for p, c in itertools.pairwise(calls[1:])),
        "ack": hold.ack - after,
        "flush": closing.flush - after,
        "first": calls[0].entry - grant_end,
    }
    if timed:
        metrics.update(
            wait=median(c.granted - c.start for c in calls[2:]),
            postwait=median(c.entry - c.granted for c in calls[2:]),
            prior_to_grant=median(c.granted - c.prior for c in calls[2:]),
            cold_panel=calls[0].ready - calls[0].reserved,
        )
    return end, Run(metrics, cancel, next_index)


def replay(text):
    require(text.endswith("\n"), "incomplete record")
    stream = iter(text.splitlines())
    groups = {"main": [], "timed": [], "plain": []}
    end = 0
    for i, expected in enumerate(schedule(), 1):
        mode, block, pos, kind = expected
        end, run = parse(stream, i, expected, end)
        if pos == 0:
            groups[mode].append({})
        groups[mode][block][kind] = run
    require(next(stream, None) is None, "trailing data")
    return groups


def summarize(blocks):
    keys = blocks[0]["base"].times.keys()
    report = {
        kind: {key: median(b[kind].times[key] for b in blocks) for key in keys}
        for kind in KINDS
    }
    for kind in KINDS:
        report[kind]["cancellations"] = sum(b[kind].cancellations for b in blocks)
        report[kind]["next_indices"] = sorted({b[kind].next_index for b in blocks})
    for left, right in (("fast", "base"), ("empty", "base"), ("empty", "fast")):
        report[left + "-" + right] = section = {}
        for key in keys:
            pairs = [b[left].times[key] - b[right].times[key] for b in blocks]
            section[key] = {
                "median_ns": median(pairs),
                "faster": sum(x < 0 for x in pairs),
                "min_ns": min(pairs),
                "max_ns": max(pairs),
            }
            if left == "empty" and right == "fast":
                for first in (left, right):
                    subset = [
                        v
                        for b, v in zip(blocks, pairs, strict=True)
                        if next(k for k in b if k != "base") == first
                    ]
                    section[key][first + "_earlier_ns"] = median(subset)
    return report


if __name__ == "__main__":
    result = replay(DATA.read_text(encoding="ascii"))
    print(
        json.dumps(
            {mode: summarize(blocks) for mode, blocks in result.items()}, indent=2
        )
    )
