"""Reproducible integer checks. Only in the namespace built by run.sh."""

import json
import runpy
import struct
from dataclasses import asdict, replace
from pathlib import Path

m = runpy.run_path("/meter.py")
NS, MS, LIMIT, MARGIN = [m[x] for x in ("NS", "MS", "LIMIT", "MARGIN")]
fixture, measure, link, Meter = [m[x] for x in ("fixture", "measure", "link", "Meter")]
start = m["Stamp"](1_800_000_000 * NS, 4800 * NS, 4800 * NS)
rows = m["PATHS"]
rejected = []


def reject(label, fn, reason):
    try:
        fn()
    except (ValueError, FileNotFoundError, BlockingIOError) as exc:
        if isinstance(reason, str):
            assert str(exc) == reason, (label, exc)
        else:
            assert isinstance(exc, reason)
        rejected.append(label)
        return
    raise AssertionError(label)


def decode(row, center=None, shift=0):
    p = fixture(row, start, 123, center, shift)
    return measure(p, p.rx.plus(row["read_lag_ns"]))


def summaries(z):
    return {**asdict(z), "fits": z.fits(), "narrow": z.narrow(), "initial": z.initial()}


def saved():
    # Keep both profiles separate. They were not taken from one time series.
    evidence = []
    for row in rows:
        a = decode(row)
        assert a.initial() and not a.fits() and not a.narrow()
        assert a.low == row["offset_ns"][0] - 1 and a.high == row["offset_ns"][1]
        assert a.low2 // 2 == row["correction_ns"][0] - 1
        assert 0 <= -(-a.high2 // 2) - row["correction_ns"][1] <= 1
        assert a.center == (row["t2_floor_ns"] + row["t3_floor_ns"] - row["t4_ns"]) // 2
        evidence.append(a)
    delta = LIMIT - MARGIN
    lower = max(z.center - delta for z in evidence)
    upper = min(z.center + delta for z in evidence)
    assert (lower, upper) == (639184713, 648875683)
    for k, ok in [(lower, False), (lower + 1, True), (upper - 1, True), (upper, False)]:
        assert all(decode(r, shift=k).narrow() for r in rows) == ok
    tests = []
    for correction in (610 * MS, evidence[0].center, evidence[1].center):
        values = [decode(r, shift=correction) for r in rows]
        # Counterfactual upper bound assuming a verified sample-specific root delay.
        # Keep the full 8 ms, 3 ms, and 1 ns. Not an implemented client option.
        by_span = [
            z.fits() and abs(z.center) + (z.span + 1) // 2 + 11 * MS + 1 < LIMIT
            for z in values
        ]
        tests.append(
            {
                "applied_ns": correction,
                "remaining": [summaries(z) for z in values],
                "per_span_arithmetic_only": by_span,
            }
        )
    assert [z["narrow"] for z in tests[0]["remaining"]] == [True, False]
    assert all(z["fits"] for z in tests[0]["remaining"])
    assert [t["per_span_arithmetic_only"] for t in tests] == [
        [True, True],
        [True, True],
        [False, True],
    ]
    return {
        "original": [summaries(z) for z in evidence],
        "common_open_ns": [lower, upper],
        "tests": tests,
    }


def series():
    # The input evolves at the specified effective rate, capped at the original 610 ms.
    trials = []
    for sign in (-1, 1):
        for ppm in (0, 500, 1000, 1900, 2000):
            events = {
                "sign_no_longer_proven": None,
                "both_intervals_inside": None,
                "wire_inside": None,
                "zero": None,
            }
            for sec in range(1221):
                applied = min(610 * MS, sec * ppm * 1000)
                offset = sign * (610 * MS - applied)
                estimates = [decode(row, offset) for row in rows]
                assert all(t.center == offset for t in estimates)
                marks = (
                    not all(t.initial() for t in estimates),
                    all(t.fits() for t in estimates),
                    all(t.narrow() for t in estimates),
                    offset == 0,
                )
                for name, met in zip(events, marks, strict=True):
                    if met and events[name] is None:
                        events[name] = sec
                if offset == 0:
                    break
            if ppm:
                assert (
                    events["wire_inside"]
                    == (610 * MS - (LIMIT - MARGIN)) // (ppm * 1000) + 1
                )
            else:
                assert all(v is None for v in events.values())
            trials.append({"sign": sign, "net_ppm": ppm, "first_integer_s": events})
    # Sensitivity to uncompensated frequency error during a 305 s command.
    residuals = []
    for ppm in (-100, -75, 0, 75, 100):
        z = [decode(row, 305 * ppm * 1000) for row in rows]
        residuals.append([ppm, z[0].center, all(v.narrow() for v in z)])
    assert [x[2] for x in residuals] == [False, True, True, True, False]
    return {"trials": trials, "uncompensated_ppm_ns_narrow": residuals}


def checks():
    row = rows[0]
    p = fixture(row, start.plus(NS), 9, 610 * MS)
    now = p.rx.plus(row["read_lag_ns"])
    z = measure(p, now)
    for name, q, reason in (
        ("wrong-source", replace(p, chain=("other",)), "identity"),
        ("wrong-nonce", replace(p, request=p.request[:-1] + b"z"), "nonce"),
        ("header", replace(p, reply=b"\x64" + p.reply[1:]), "header"),
        ("packet-size", replace(p, reply=p.reply[:-1]), "nonce"),
        ("late-t1", replace(p, late=100 * MS), "brackets"),
        ("late-t4", replace(p, tail=100 * MS), "brackets"),
        (
            "negative-root",
            replace(p, reply=p.reply[:4] + struct.pack("!i", -1) + p.reply[8:]),
            "root-delay",
        ),
        (
            "uncertainty",
            replace(p, reply=p.reply[:8] + struct.pack("!I", 512) + p.reply[12:]),
            "wire-budget",
        ),
        (
            "order",
            replace(p, reply=p.reply[:32] + p.reply[40:] + p.reply[32:40]),
            "order",
        ),
    ):
        reject(name, lambda q=q: measure(q, now), reason)
    for name, t, reason in (
        ("real-step", replace(now, real=now.real + 3 * MS), "discontinuity"),
        ("suspend", replace(now, boot=now.boot + MS), "discontinuity"),
        ("age", p.tx.plus(1200 * MS), "age"),
    ):
        reject(name, lambda t=t: measure(p, t), reason)
    assert measure(p, p.tx.plus(1200 * MS - 1)) == z
    a = (p.tx, z)
    q = fixture(row, p.tx.plus(NS), 10, 610 * MS)
    qnow = q.rx.plus(row["read_lag_ns"])
    v = measure(q, qnow)
    reject("overlap", lambda: link(a, p, z, now), "overlap")
    reject("anchor-age", lambda: link(a, q, v, p.tx.plus(2400 * NS)), "anchor-age")
    link(a, q, v, p.tx.plus(2400 * NS - 1))
    bound = z.mapping + 345 * MS - z.reserve - v.reserve
    reject(
        "anchor-delta",
        lambda: link(a, q, replace(v, mapping=bound), qnow),
        "anchor-map",
    )
    link(a, q, replace(v, mapping=bound - 1), qnow)
    # Strict equality rejected on each side of both intervals, independently.
    zero = decode(row, 0)
    for field, value in (
        ("low", -LIMIT),
        ("high", LIMIT),
        ("low2", -2 * LIMIT),
        ("high2", 2 * LIMIT),
    ):
        assert not replace(zero, **{field: value}).narrow()
        assert replace(zero, **{field: value + (-1 if value > 0 else 1)}).narrow()
    for sign in (-1, 1):
        for magnitude, allowed in (
            (MARGIN - 1, False),
            (MARGIN, False),
            (MARGIN + 1, True),
            (NS - MARGIN, True),
            (NS - MARGIN + 1, False),
        ):
            assert decode(row, sign * magnitude).initial() == allowed
        for magnitude, allowed in ((LIMIT - MARGIN - 1, True), (LIMIT - MARGIN, False)):
            assert decode(row, sign * magnitude).narrow() == allowed

    def attempt(name, point, t1, t2, reason):
        path = Path(name)
        path.write_bytes(b"armed")
        path.chmod(0o600)
        meter = Meter(path, start)
        sent = []
        clock = iter((t1, t2))
        reject(
            name,
            lambda: meter.issue(
                point, lambda: next(clock), lambda b: sent.append(b) or 64
            ),
            reason,
        )
        assert not sent and meter.closed and path.read_bytes() == b"spent"

    attempt("between-checks", p, now, now.plus(MS), "qualification")
    attempt(
        "expired-on-write", p, p.tx.plus(1200 * MS - 1), p.tx.plus(1200 * MS), "expired"
    )
    exp = fixture(row, start.plus(90 * NS - row["t4_ns"] - 100), 501, 610 * MS)
    attempt("90s", exp, start.plus(90 * NS - 1), start.plus(90 * NS), "qualification")
    reject("missing", lambda: Meter("permit", start), FileNotFoundError)
    m["provision"]()
    meter = Meter("permit", start)
    reject("second-writer", lambda: Meter("permit", start), BlockingIOError)
    sent = []

    def record(data):
        assert Path("permit").read_bytes() == b"spent"
        sent.append(data)
        return len(data)

    meter.issue(p, lambda: now, record)
    repeat = replace(
        q, request=p.request, reply=q.reply[:24] + p.request[-8:] + q.reply[32:]
    )
    reject("replay", lambda: meter.issue(repeat, lambda: qnow, record), "replay")
    assert len(sent) == 1 and meter.closed
    Path("permit").write_bytes(b"sp")
    reject("damaged", lambda: Meter("permit", start), "invalid-state")
    return rejected


print(
    json.dumps(
        {"case": "model", "saved": saved(), "rate": series(), "rejected": checks()},
        allow_nan=False,
    )
)
