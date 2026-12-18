"""Offline replay of the four synthetic GAPENGINE1 tapes. All timings are ns."""

import json
import re
from pathlib import Path
from statistics import median

RAW = Path(__file__).resolve().parents[3] / "docs/gb202-gap-engine-20261218/raw"
RUNS = ((0, "base"), (0, "wake"), (1, "wake"), (1, "base"))
PHASES = (200, 800, 1400, 2000, 2600)
TTL = 350_000_000
POLL = 3_000_000
MS = 1_000_000


def check(ok, label):
    if not ok:
        raise ValueError(label)


def numbers(fields):
    check(
        all(re.fullmatch(r"0|[1-9][0-9]{0,18}", x) and int(x) < 2**63 for x in fields),
        "unsigned fields",
    )
    return tuple(map(int, fields))


def parse(raw, block):
    check(raw.endswith(b"\n") and b"\r" not in raw, "incomplete tape")
    lines = iter(raw[:-1].decode("ascii").split("\n"))

    def take(tag):
        line = next(lines, "")
        check(line.startswith(tag + " "), "expected " + tag)
        return line[len(tag) + 1 :]

    def unique_keys(items):
        check(len(dict(items)) == len(items), "duplicate snapshot field")
        return dict(items)

    def snapshot(tag, n):
        expected = {
            "schema": "neuro/miner-ledger/frame/v1",
            "bytes": 1417,
            "frames": 1,
            "connection": 1,
            "jobs": 1,
            "open": [{"job_id": "controlled", "series": 1, "next": n, "uncertain": 0}],
        }
        actual = json.loads(take(tag), object_pairs_hook=unique_keys)
        check(
            json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True),
            "ledger snapshot",
        )

    group, generation, warm, count = take("group").split()
    check(
        (group, warm, count) == (str(block), "5", "10")
        and re.fullmatch("[0-9a-f]{32}", generation),
        "group",
    )
    last_end = last_ms = 0

    def write(seq):
        nonlocal last_end, last_ms
        lo, hi, tag, ms, num, rate, trim = take("write").split()
        lo, hi, ms, num, rate, trim = numbers((lo, hi, ms, num, rate, trim))
        check(
            tag == "NIF1"
            and (num, rate, trim) == (seq, 1000 * (seq % 2 == 0), int(seq == 1))
            and last_end <= lo <= hi
            and last_ms <= ms,
            "command",
        )
        # Both origins were shifted to 1 s. The millisecond wall clock is
        # truncated independently at each end. This is a capture check only.
        check(ms > 0 and lo > 0 and abs(lo - ms * MS) < MS, "NIF1 clock")
        if seq == 1:
            check((lo, ms) == (1_000_000_000, 1000), "capture origin")
        last_end, last_ms = hi, ms
        return lo, hi, ms * MS + TTL

    def hold(i):
        lo, hi, expiry = write(2 * i + 1)
        *fields, gen = take("NDRAIN2").split()
        seq, seen, admit, submit, done, ack, tiles = numbers(fields)
        check(
            gen == generation and seq == 2 * i + 1 and tiles == 61440 * i,
            "HOLD identity",
        )
        check(lo <= seen <= ack < min(lo + TTL, expiry), "HOLD timing")
        return lo, hi, seen, admit, submit, done, ack

    _, _, seen, a, s, previous, ack = hold(0)
    check(a == s == previous == 0, "initial HOLD")
    rows = []
    finished = 0
    for i in range(15):
        lo, hi, expiry = write(2 * i + 2)
        seq, done, admit, prior = numbers(take("NRESUME1").split())
        rb, re_, rs, ra, submit, rd, rack = hold(i + 1)
        check(
            (seq, prior, ra, rd) == (2 * i + 2, previous, admit, done), "resume chain"
        )
        *fields, digest = take("panel").split()
        phase = PHASES[(3 * (i % 5) + i // 5 + block) % 5]
        check(
            numbers(fields) == (i, phase, i, i + 1)
            and re.fullmatch("[0-9a-f]{64}", digest),
            "panel",
        )
        (
            start,
            granted,
            reserved,
            ready,
            submitted,
            read,
            entry,
            miss,
            deadline,
            poll,
            polled,
            leaving,
            end,
            completed,
            verified,
            finish,
        ) = numbers(take("marks").split())
        # Monotonic bounds for the fixture. The original wall clock cannot be reconstructed.
        check(admit < min(lo + TTL, expiry), "GRANT expired")
        # In this capture expiry never caps the 3 ms control poll. Its origin
        # is the end of the last read inside admit_prepared, before admission.
        check(
            ready + read <= deadline - POLL <= admit and deadline < expiry - MS,
            "final read deadline",
        )
        check(
            finished <= start <= seen <= ack
            and ack + phase * 1000
            <= lo
            <= granted
            <= reserved
            <= ready
            <= admit
            <= submitted
            <= submit
            <= entry
            <= miss
            and read <= admit - ready,
            "admission",
        )
        check(
            miss <= rb <= polled
            and miss <= poll <= polled <= leaving
            and leaving >= max(deadline, entry + 3_200_000)
            and leaving <= end == done <= completed <= verified <= finish <= rs,
            "callback",
        )
        snapshot("active", i + 1)
        snapshot("held", i + 1)
        # A reader can see bytes before the writer returns. Durations cannot be negative.
        row = {
            "panel": digest,
            "phase": phase,
            "phase_end": hi - ack,
            "ack_entry": entry - ack,
            "ack_done": done - ack,
            "prepare": ready - reserved,
            "post_wait": entry - granted,
            "callback": done - entry,
            "done_ack": rack - done,
            "hold": max(0, rack - re_),
            "hold_hi": rack - rb,
        }
        for key, t in (
            ("wait", granted),
            ("admit", admit),
            ("entry", entry),
            ("miss", miss),
            ("done", done),
        ):
            row[key], row[key + "_hi"] = max(0, t - hi), t - lo
        rows.append(row)
        seen, previous, ack, finished = rs, done, rack, finish
    snapshot("final", 15)
    check(
        numbers(take("counters").split())
        == (15, 15, 15, 15, 921600, 0, 0, 0, 0, 0, 0, 0, 0, 1, 1)
        and numbers(take("reopen").split()) == (1, 15, 2, 0)
        and next(lines, None) is None,
        "final state",
    )
    return generation, rows


def replay(records):
    check(set(records) == {f"{p}-{v}.txt" for p, v in RUNS}, "four tapes required")
    runs, generations = {}, set()
    for p, v in RUNS:
        generation, rows = parse(records[f"{p}-{v}.txt"], p)
        check(generation not in generations, "duplicate generation")
        generations.add(generation)
        runs[p, v] = rows
    panels = [r["panel"] for r in runs[0, "base"]]
    check(
        len(set(panels)) == 15
        and all([r["panel"] for r in rows] == panels for rows in runs.values()),
        "panel mismatch",
    )
    pairs = [
        (runs[p, "base"][i], runs[p, "wake"][i]) for p in range(2) for i in range(5, 15)
    ]

    def compare(key):
        a, b = ([r[j][key] for r in pairs] for j in (0, 1))
        gains = [x - y for x, y in zip(a, b)]
        result = {
            "base": median(a),
            "wake": median(b),
            "gain": median(gains),
            "base_max": max(a),
            "wake_max": max(b),
            "wins": sum(g > 0 for g in gains),
            "worst_gain": min(gains),
        }
        high = key + "_hi"
        if high in pairs[0][0]:
            lower = [x[key] - y[high] for x, y in pairs]
            upper = [x[high] - y[key] for x, y in pairs]
            result.update(
                base_hi=median(x[high] for x, _ in pairs),
                wake_hi=median(y[high] for _, y in pairs),
                gain_low=median(lower),
                gain_high=median(upper),
                worst_lower=min(lower),
                strict_losses=sum(d < 0 for d in upper),
                strict_wins=sum(d > 0 for d in lower),
            )
        return result

    metrics = "wait admit entry miss done phase_end ack_entry ack_done post_wait prepare callback hold done_ack"
    return {
        "pairs": len(pairs),
        "median_ns": {k: compare(k) for k in metrics.split()},
        "phase_gain_ns": {
            str(ph): median(
                x["entry"] - y["entry"] for x, y in pairs if x["phase"] == ph
            )
            for ph in PHASES
        },
        "cold_ns": {
            v: [{k: runs[p, v][0][k] for k in ("prepare", "entry")} for p in range(2)]
            for v in ("base", "wake")
        },
    }


def read_records(root=RAW):
    return {f"{p}-{v}.txt": (root / f"{p}-{v}.txt").read_bytes() for p, v in RUNS}


if __name__ == "__main__":
    print(json.dumps(replay(read_records()), indent=2))
