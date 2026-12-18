"""Audit published GAPFAST1 synthetic tapes offline. Durations are nanoseconds."""

import json
import re
from collections import namedtuple
from pathlib import Path
from statistics import median

RAW = Path(__file__).resolve().parents[3] / "docs/gb202-gap-fast-20261218/raw"
TAGS = ("stock-OFF", "stock-ON", "candidate-OFF", "candidate-ON")
TTL, POLL, GRID = 350_000_000, 3_000_000, 61_440
Flush = namedtuple(
    "Flush",
    "at deadline read attempts cancels tiles profiles start granted "
    "reserved ready submitted completed verified finished",
)
Event = namedtuple("Event", "lo hi seen admit submit done ack tiles flush")
Call = namedtuple(
    "Call",
    "number seq index entry deadline prior start granted reserved ready submitted",
)


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def number(s):
    check(re.fullmatch(r"0|[1-9][0-9]{0,18}", s) and int(s) < 2**63, "unsigned field")
    return int(s)


def tape(raw):
    check(raw.endswith(b"\n") and b"\r" not in raw, "incomplete capture")
    lines = iter(raw[:-1].decode("ascii").split("\n"))

    def take(tag):
        line = next(lines, None)
        if tag is None:
            check(line is None, "trailing records")
        else:
            check(line and line.startswith(tag + " "), "expected " + tag)
            return line[len(tag) + 1 :]

    return take


def wire(take, block=None):
    """The first HOLD binds a series without a group header to its generation."""
    gen = None
    if block is not None:
        p, gen, warm, n = take("group").split()
        check((p, warm, n) == (str(block), "3", "9"), "header")
    events = [None]  # 1-based command numbers
    wall = end = flushed = 0
    for seq in range(1, 8 if block is None else 38):
        a, b, tag, stamp, num, duty, trim = take("write").split()
        lo, hi, ms = map(number, (a, b, stamp))
        positive = seq % 3 == 2
        check(
            tag == "NIF1"
            and (number(num), number(duty), number(trim))
            == (seq, 1000 * positive, int(seq == 1)),
            "command",
        )
        # These tapes independently rebase wall milliseconds and monotonic ns at the first write.
        check(
            end <= lo <= hi and wall <= ms and abs(ms * 1_000_000 - lo) < 1_000_000,
            "write clock",
        )
        wall, end = ms, hi
        if positive:
            n, done, admit, prior = map(number, take("NRESUME1").split())
            check(0 <= admit - lo < TTL, "grant TTL")
            check(
                events[-1].ack <= lo and admit <= done and prior == events[-1].done,
                "resume",
            )
            seen = submit = ack = tiles = None
        else:
            *fields, identity = take("NDRAIN2").split()
            if gen is None:
                gen = identity
            n, seen, admit, submit, done, ack, tiles = map(number, fields)
            check(identity == gen and re.fullmatch("[0-9a-f]{32}", gen), "generation")
            check(lo <= seen <= ack and ack - lo < TTL, "HOLD timing")
            if seq == 1:
                check(admit == submit == done == tiles == 0, "initial HOLD")
            elif seq % 3 == 1:
                h = events[-1]
                check(
                    h.ack <= lo
                    and (admit, submit, done, tiles)
                    == (h.admit, h.submit, h.done, h.tiles),
                    "renewal",
                )
        check(n == seq, "event sequence")
        z = None
        if block is not None:
            fields = take("at_flush").split()
            check(len(fields) == len(Flush._fields), "profile size")
            absent = set(range(8, 15)) if seq == 1 else ({14} if seq == 2 else set())
            check(
                {i for i, x in enumerate(fields) if x == "-"} == absent,
                "profile fields",
            )
            z = Flush(*(None if x == "-" else number(x) for x in fields))
            attempts = seq // 3
            check(
                z.attempts == z.profiles == attempts
                and z.tiles == GRID * attempts
                and flushed <= z.at,
                "profile accounting",
            )
            flushed = z.at
            if positive:
                check(events[-1].flush.at <= lo and done <= z.at, "resume flush")
            else:
                check(
                    z.tiles == tiles
                    and lo <= z.deadline - POLL <= seen
                    and z.start <= seen <= ack <= z.at,
                    "HOLD profile",
                )
                if seq % 3 == 1 and seq > 1:
                    check(events[-1].flush.at <= lo, "renewal write")
        events.append(Event(lo, hi, seen, admit, submit, done, ack, tiles, z))
    return gen, events


def snapshot(text, expected):
    def unique(items):
        check(len(dict(items)) == len(items), "duplicate field")
        return dict(items)

    obj = json.loads(text, object_pairs_hook=unique)
    target = {
        "schema": "neuro/miner-ledger/frame/v1",
        "bytes": 1409,
        "frames": 1,
        "connection": 1,
        "jobs": 1,
        "open": [{"job_id": "controlled", "series": 1, "next": expected, "uncertain": 0}],
    }
    check(
        json.dumps(obj, sort_keys=True) == json.dumps(target, sort_keys=True),
        "ledger summary",
    )


def single(raw, block):
    take = tape(raw)
    gen, wire_events = wire(take, block)
    calls = [tuple(map(number, take("entry").split())) for _ in range(12)]
    rows = []
    index = 0
    for i, (num, seq, entry, attempt, count, deadline) in enumerate(calls):
        check(
            (num, seq, attempt, count) == (i, 3 * i + 2, index, index + 1),
            "entry index",
        )
        pre, grant, hold, renewal = wire_events[seq - 1 : seq + 3]
        p, g, h, r = (e.flush for e in (pre, grant, hold, renewal))
        phase = 400_000 + 800_000 * ((i + block) % 3)
        check(
            pre.ack + phase
            <= grant.lo
            <= g.granted
            <= g.reserved
            <= g.ready
            <= grant.admit
            <= g.submitted
            <= hold.submit
            <= entry
            <= hold.lo
            and p.start == g.start
            and g.read <= grant.admit - g.ready,
            "admission",
        )
        check(
            deadline == g.deadline
            and grant.admit <= deadline <= grant.admit + POLL
            and (grant.admit, grant.done) == (hold.admit, hold.done),
            "grant correlation",
        )
        check(
            hold.hi
            <= grant.done
            <= g.completed
            <= g.verified
            <= g.at
            <= h.finished
            <= h.start
            <= h.deadline - POLL
            and g.finished == p.finished,
            "miss ordering",
        )
        check(
            h.finished == r.finished
            and g.submitted == h.submitted == r.submitted
            and g.completed == h.completed == r.completed,
            "completion chain",
        )
        check(p.cancels == g.cancels == h.cancels == index - i, "early cancellation")
        extra = r.cancels - h.cancels
        check(
            extra in (0, 1) and h[8:12] == r[8:12] and h.read == r.read, "reservation"
        )
        if extra:
            check(
                h.granted < deadline
                and h.start
                <= h.granted
                <= h.reserved
                <= h.ready
                <= h.deadline - POLL - h.read
                and h.at <= r.verified <= r.start <= r.deadline - POLL,
                "cancellation",
            )
        else:
            check(
                h.start == r.start
                and g.read == h.read
                and g[8:12] == h[8:12]
                and g.verified == h.verified == r.verified,
                "unexpected preparation",
            )
        until = wire_events[seq + 3].lo if i < 11 else 2**63
        check(not any(hold.lo <= c[2] < until for c in calls), "entry during HOLD")
        index += 1 + extra
        snapshot(take("settled"), index)
        rows.append(
            {
                "extra": extra,
                "hold": max(0, hold.ack - hold.hi),
                "hold_hi": hold.ack - hold.lo,
                "entry": max(0, entry - grant.hi),
                "entry_hi": entry - grant.lo,
                "reserve": g.reserved - g.granted,
                "done": grant.done - hold.hi,
                "settle": r.start - r.verified if extra else None,
            }
        )
    snapshot(take("final"), index)
    check(
        list(map(number, take("stats").split()))
        == [12] * 4 + [index - 12, 12 * GRID] + [0] * 6
        and list(map(number, take("restart").split())) == [1, index, 1],
        "restart",
    )
    take(None)
    return gen, rows


def series(raw):
    take = tape(raw)
    gen, events = wire(take)
    calls = []
    for _ in range(36):
        fields = take("call").split()
        check(len(fields) == len(Call._fields), "call size")
        calls.append(Call(*map(number, fields)))
    restart = tuple(map(number, take("restart").split()))
    take(None)
    rows = []
    for burst, seq in enumerate((2, 5)):
        grant, hold = events[seq : seq + 2]
        group = calls[18 * burst : 18 * burst + 18]
        first, last = group[0], group[-1]
        check(
            first.prior == events[seq - 1].done
            and grant.admit
            <= first.submitted
            <= first.entry
            <= grant.done
            == group[1].prior,
            "first completion",
        )
        check(
            last.ready
            <= hold.admit
            <= last.submitted
            <= hold.submit
            <= last.entry
            <= hold.lo
            <= hold.hi
            <= hold.done
            <= hold.seen
            and hold.tiles == 18 * (burst + 1) * GRID,
            "last completion",
        )
        until = events[5].lo if not burst else 2**63
        check(not any(hold.lo <= c.entry < until for c in calls), "entry during HOLD")
        check(first.index in ((18, 19) if burst else (0,)), "series start")
        for i, c in enumerate(group):
            check(
                (c.number, c.seq, c.index) == (18 * burst + i, seq, first.index + i),
                "call index",
            )
            check(
                grant.lo <= c.granted <= c.reserved <= c.ready <= c.submitted <= c.entry
                and c.prior <= c.start <= c.granted
                and c.entry <= c.deadline <= c.submitted + POLL
                and c.submitted - grant.lo < TTL,
                "call timing",
            )
            if i:
                check(
                    group[i - 1].entry <= c.prior and c.granted < group[i - 1].deadline,
                    "prior completion or cached period",
                )
            if i >= 2:
                rows.append(
                    {"wait": c.granted - c.start, "spacing": c.entry - group[i - 1].entry}
                )
    end = calls[-1].index + 1
    series_no, next_index, cancelled, tiles = restart
    check(
        next_index in (end, end + 1)
        and (series_no, cancelled, tiles) == (1, next_index - 36, 36 * GRID),
        "series restart",
    )
    return gen, rows, next_index


def medians(rows, keys):
    return {k: median(r[k] for r in rows) for k in keys}


def replay(records):
    expected = {
        f"{kind}/{p}-{flag}.txt"
        for kind, flag in (tag.split("-") for tag in TAGS)
        for p in (0, 1)
    }
    check(
        set(records) == expected | {f"series/{tag}.txt" for tag in TAGS},
        "expected twelve tapes",
    )
    generations, report = set(), {}
    for tag in TAGS:
        kind, flag = tag.split("-")
        rows = []
        for block in (0, 1):
            gen, part = single(records[f"{kind}/{block}-{flag}.txt"], block)
            generations.add(gen)
            rows.extend(part)
        gen, steady, index = series(records[f"series/{tag}.txt"])
        generations.add(gen)
        warm = rows[3:12] + rows[15:]
        costs = [r["settle"] for r in warm if r["settle"] is not None]
        report[tag] = {
            "calls": len(rows),
            "extra": sum(r["extra"] for r in rows),
            "measured": len(warm),
            "measured_extra": len(costs),
            "max_hold_ns": max(r["hold"] for r in warm),
            "median_ns": medians(
                warm, ("hold", "hold_hi", "entry", "entry_hi", "reserve")
            ),
            "settle_ns": median(costs) if costs else None,
            "series_next": index,
            "steady_intervals": len(steady),
            "steady_ns": medians(steady, ("wait", "spacing")),
            "bursts_ns": [
                medians(part, ("wait", "spacing"))
                for part in (steady[:16], steady[16:])
            ],
        }
    check(len(generations) == 12, "duplicate generation")
    return report


def read_records(root=RAW):
    return {
        p.relative_to(root).as_posix(): p.read_bytes() for p in root.glob("*/*.txt")
    }


if __name__ == "__main__":
    print(json.dumps(replay(read_records()), indent=2))
