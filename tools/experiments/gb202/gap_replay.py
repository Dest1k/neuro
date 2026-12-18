"""Idle-only RequestGate replay with virtual nanoseconds and in-memory publication.

Run on the current checkout. To reproduce the archived float behavior, put
this file at the same path in a clean tree of 5afdca3 and use --historical.
"""

import argparse
import csv
import hashlib
import json
import sys
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools"))
from inference_control import Policy, RequestGate
from vllm_signals import Snapshot

M = 1_000_000
idle = Snapshot(0, 0, None, None, None, False, False)


class Run:
    def __init__(self, origin=600000):
        self.base = origin * 1000 * M
        self.t = -2000 * M
        self.sent = []
        self.g = RequestGate(
            self.emit, Policy(), decode=False, clock=lambda: self.base + self.t
        )

    def emit(self, decision, epoch, snapshot):
        self.sent.append(
            [self.t, epoch, decision.reason, decision.permille, decision.release]
        )

    def at(self, ns):
        assert self.t <= ns
        self.t = ns
        return self.g

    def arrive(self, ns):
        old = len(self.sent)
        (ticket,) = self.at(ns).arrive()
        assert len(self.sent) == old + 1 and self.sent[-1][:4] == [
            ns,
            ticket.epoch,
            "request",
            0,
        ]
        self.g.payload(ticket)
        return ticket

    def poll(self, ns, sample=idle, duration=0):
        self.at(ns - duration)

        def read():
            self.at(ns)
            return sample

        n = len(self.sent)
        d = self.g.observe(read)
        assert not self.g.failed and len(self.sent) == n + 1
        assert self.sent[-1][2:] == [d.reason, d.permille, d.release]
        assert (d.reason == "idle" and d.permille == 1000) or (
            d.reason != "idle" and d.permille == 0
        )
        return d.reason

    def start(self):
        ticket = self.arrive(-20 * M)
        self.at(0).end(ticket)
        assert len(self.sent) == 1  # end resets without an extra zero in idle-only mode
        return self

    def first(self):
        return next((t for t, _, _, d, _ in self.sent if d and t >= 0), None)

    def save(self, name, traces):
        assert name not in traces
        traces[name] = {"origin_ns": self.base, "sent": self.sent}


def gap(stop, phase, *, tick=60, origin=600000, trace=None, traces=None):
    """Half-open gap. Ingress wins a tie. Delay measured at the in-memory callback."""
    r = Run(origin).start()
    for t in range(phase * M, stop, tick * M):
        r.poll(t)
    first = r.first()
    assert all(
        a == "idle-check" if first is None or t < first else a == "idle"
        for t, _, a, _, _ in r.sent
        if t >= 0
    )
    r.arrive(stop)
    assert r.poll(stop) == "arrival"
    if trace:
        r.save(trace, traces)
    return first


def run(dest, historical):
    if not __debug__:
        raise RuntimeError("assertions required")
    source = ROOT / "docs/cycle1-wave-gaps.json"
    assert (
        hashlib.sha256(source.read_bytes()).hexdigest()
        == "497ddb9055a8d988fdf362c74edcd4145cd146c0e5e70873c1729d337bf56121"
    )
    dest.mkdir(mode=0o700)
    traces = {}

    def write(name, columns, rows):
        with (dest / name).open("x", newline="") as out:
            w = csv.writer(out, lineterminator="\n")
            w.writerow(columns.split())
            w.writerows(rows)

    # Independent grid oracle for 60 ms: the seventh observation spans 360 ms.
    grid = []
    for phi in (0, 30):
        for ms in (120, 250, 349, 350, 351, 359, 360, 361, 375, 389, 390, 391, 450):
            t = gap(ms * M, phi, trace=f"gap-{ms}-{phi}", traces=traces)
            expected = 360 + phi
            assert t == (expected * M if ms > expected else None)
            grid.append(
                [
                    ms,
                    phi,
                    None if t is None else t // M,
                    int(t is None),
                    0 if t is None else ms - t // M,
                ]
            )
    write("grid.csv", "gap_ms phase_ms first_ms censored allowed_ms", grid)

    # Only independent limits from the published aggregates. No sample order, pairing or imputation.
    doc = json.loads(source.read_bytes(), parse_float=Decimal)
    assert [(k, s["delay_ms"], s["count"]) for k in doc for s in doc[k]] == [
        ("short", 120, 17),
        ("short", 17000, 2),
        ("mixed", 250, 1),
    ]
    bounds = []
    for label, groups in doc.items():
        for s in groups:
            for endpoint in ("to_client_ms", "to_accept_ms"):
                z = s[endpoint]
                assert 0 < z["min"] <= z["median"] <= z["max"]
                a, b = z["min"] * M, z["max"] * M
                assert a == int(a) and b == int(b)
                for phi in (0, 30):
                    # Each limit is a separate hypothetical gap, with the same end and clock phase.
                    results = [gap(int(x), phi) for x in sorted({a, b})]
                    ideal = (360 + phi) * M
                    assert all(
                        t == (ideal if x > ideal else None)
                        for x, t in zip(sorted({a, b}), results, strict=True)
                    )
                    if b <= ideal:
                        low = high = 0
                    elif a > ideal:
                        low = high = s["count"]
                    else:
                        low, high = 1, s["count"] - 1
                    assert low == high == (2 if s["delay_ms"] == 17000 else 0)
                    bounds.append(
                        [
                            label,
                            s["delay_ms"],
                            s["count"],
                            endpoint,
                            z["min"],
                            z["max"],
                            phi,
                            low,
                            high,
                            s["count"] - high,
                        ]
                    )
    write(
        "bounds.csv",
        "group nominal_ms n endpoint min_ms max_ms phase_ms grants_min grants_max censored_min",
        bounds,
    )

    # Prior grant, nested admission, partial end, no confirmation and an obsolete duplicate.
    r = Run()
    for ms in (-1300, -1120, -940):
        r.poll(ms * M)
    assert r.sent[-1][3] == 1000
    outer = r.arrive(-900 * M)
    inner = r.arrive(-800 * M)
    r.at(-720 * M).end(inner)
    r.at(-680 * M).disconnected(outer)
    assert r.sent[-1][2] == "unconfirmed"
    for ms in (-640, -460, -280, -100):
        assert (
            r.poll(ms * M) == "arrival"
        )  # empty gauges alone cannot close an open ticket
    r.at(0).end(outer)
    for ms in (0, 60, 120, 180, 240, 300, 360):
        if ms == 240:
            r.at(210 * M).end(inner)
        r.poll(ms * M)
    assert r.first() == 360 * M and sum(x[3] > 0 for x in r.sent) == 2
    r.save("nested", traces)

    # Two short gaps may not be pooled, even on the same Gate.
    r = Run().start()
    for offset in (0, 300):
        for ms in (0, 60, 120, 180):
            r.poll((offset + ms) * M)
        ticket = r.arrive((offset + 240) * M)
        r.at((offset + 300) * M).end(ticket)
    for ms in range(600, 961, 60):
        r.poll(ms * M)
    assert r.first() == 960 * M
    r.save("reset", traces)

    # A stale scrape that straddles end is superseded and publishes nothing.
    r = Run()
    ticket = r.arrive(-10 * M)

    def crossing():
        r.at(0).end(ticket)
        r.at(M)
        return idle

    assert r.at(-M).observe(crossing).reason == "superseded" and len(r.sent) == 1
    for ms in range(60, 421, 60):
        r.poll(ms * M)
    assert r.first() == 420 * M
    r.save("crossing", traces)

    # Poll before ingress at an equal timestamp gives two publications, zero duration.
    r = Run().start()
    for ms in range(0, 361, 60):
        r.poll(ms * M)
    r.arrive(360 * M)
    assert [x[3] for x in r.sent[-2:]] == [1000, 0] and r.first() == r.sent[-1][
        0
    ] == 360 * M
    r.save("opposite-order", traces)

    for elapsed in (200 * M - 1, 200 * M):
        r = Run().start()
        r.poll(0)
        assert r.poll(elapsed, duration=elapsed) == (
            "signal-error" if elapsed == 200 * M else "idle-check"
        )
        for ms in (360, 540, 720):
            r.poll(ms * M)
        assert r.first() == (720 if elapsed == 200 * M else 360) * M
        r.save("scrape-ns-" + str(elapsed), traces)

    r = Run().start()
    for ms in (0, 120, 471, 591, 711, 831):
        r.poll(ms * M)
    assert r.first() == 831 * M
    r.save("poll-gap-351", traces)

    # Exactly 350 ms is sensitive to binary64 subtraction of absolute time in Policy.
    edges = []
    for origin in (65536, 600000):
        r = Run(origin).start()
        for t in (0, 175 * M, 350 * M - 1, 350 * M, 350 * M + 1):
            r.poll(t)
        old_rounding = historical and origin == 600000
        expected = 350 * M + int(old_rounding)
        assert r.first() == expected
        r.save(f"edge-{origin}", traces)
        sparse = Run(origin).start()
        for ms in (0, 350, 360):
            sparse.poll(ms * M)
        assert sparse.first() == (360 * M if old_rounding else None)
        sparse.save(f"continuity-{origin}", traces)
        first50 = gap(
            500 * M, 0, tick=50, origin=origin, trace=f"tick50-{origin}", traces=traces
        )
        assert first50 == (400 if old_rounding else 350) * M
        edges.append(
            [
                origin,
                repr((origin * 1000 * M + 350 * M) / 1e9 - origin)
                if historical
                else Decimal(sparse.sent[2][0] - sparse.sent[1][0]) / 1_000_000_000,
                r.first(),
                sparse.first(),
                first50 // M,
            ]
        )
    write(
        "edges.csv",
        "origin_s delta_s dense_first_ns sparse_first_ns tick50_first_ms",
        edges,
    )
    with (dest / "trace.json").open("x") as f:
        json.dump(
            {
                "columns": ["relative_ns", "epoch", "reason", "permille", "release"],
                "cases": traces,
            },
            f,
            sort_keys=True,
            allow_nan=False,
            indent=None,
        )
        f.write("\n")
    print(
        "PASS",
        len(grid),
        "synthetic gaps,",
        len(bounds),
        "aggregate/endpoint/phase rows,",
        len(traces),
        "saved synthetic traces. No hardware, metrics collection, writer or sleep.",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new directory for synthetic traces")
    parser.add_argument(
        "--historical", action="store_true", help="expect the 5afdca3 float results"
    )
    args = parser.parse_args()
    run(args.output, args.historical)
