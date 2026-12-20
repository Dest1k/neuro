"""Read-only validation of AUTH2 source withdrawal experiments."""
import csv
from hashlib import sha256
import json
from pathlib import Path
import re
import sys


def check(ok):
    if not ok:
        raise ValueError("invalid source withdrawal trace")


def read(unit, data):
    # Parse this closed series only. Hashes pin the original bytes. These
    # checks independently validate the observations and their order.
    tags = set("BRANCH CASE SYNC RUN PROBE RATE FAIL OPEN PREARM FEED SLOPE "
               "ALIGNED PROTECT WITNESS STOP SEAL CLEAN BOUND5_END".split())
    rows = iter(line for line in data.decode().splitlines() if line.partition(" ")[0] in tags)

    def exact(expected):
        check(next(rows, None) == expected)

    def fields(pattern):
        match = re.fullmatch(pattern, next(rows, ""))
        check(match)
        return tuple(map(int, match.groups()))

    def observation(kind):
        span, = fields(rf"PROBE {kind} tick=10000 freq_scaled=0 net_scaled=0 state=5 flags=0x40 "
                       r"phase=0 queue_us=0 maxerror_us=16000000 stamp_span_ns=(\d+) safe=1")
        check(span < 500_000)

    check(unit in range(1223, 1230))
    silent = unit in (1223, 1224, 1226, 1228)
    exact(f"BRANCH clean=1 loss={int(silent)}")
    exact("CASE fresh")
    exact("SYNC baseline b false")
    exact("RUN observe")
    observation("OBSERVE")
    exact("RUN baseline")
    observation("VIRGIN")
    observation("BASE")
    exact("PROBE BASELINE_OK")
    base = "RATE rc=5 tick=10000 freq=0 status=0x40 err=16000000"
    exact(base)
    if unit == 1223:
        check(next(rows, "").startswith("FAIL supervisor.c:192 "))
        exact("BOUND5_END rc=2")
        check(next(rows, None) is None)
        return {"unit": unit, "reason": "initial-message-refused"}

    exact("OPEN packet_bytes=1")
    exact("PREARM pinned=1 lease_ms=700")
    fields(r"FEED handshake_ns=(\d+)")
    rate = next(rows, None)
    while rate == base:
        rate = next(rows, None)
    check(rate == "RATE rc=5 tick=10200 freq=-1966080 status=0x40 err=16000000")
    n, m, lo, hi, wall, boot = fields(
        r"SLOPE active n=(\d+) low=1308753920 high=1308753920 mono=(\d+) "
        r"raw_min=(\d+) raw_max=(\d+) wall=(\d+) boot=(\d+)")
    check(n == 99 and 2_000_000_000 <= lo <= hi and hi - lo < 1_000_000)
    check(abs(wall-m) < 3_000_000 and abs(boot-m) < 1_000_000)
    check(lo * 1019969 <= m * 1000000 <= hi * 1019971)
    if unit >= 1226:
        check(m * 100 <= lo * 102)
    lower = None
    if unit >= 1228:
        lower, upper, a, b = fields(
            r"ALIGNED raw_min=(\d+) raw_max=(\d+) start_span=(\d+) end_span=(\d+)")
    count, bad, stale, start, end, raw = fields(
        r"PROTECT seen=(\d+) rejected=([01]) stale=([01]) start=(\d+) end=(\d+) "
        r"raw=(\d+) tick=10000 freq=0 state=5")
    check(count == 27 and (bad, stale) == ((0, 1) if silent else (1, 0)))
    check((start >= 700000000) == silent and 0 < start < end < 1300000000)
    check(0 < raw < 1300000000)
    # Earlier brake measurements used a later starting point for RAW.
    if lower is not None:
        check(max(a, b) < 500000 and lower > 0 and lower + a + b == upper == raw)
        check(raw - 1000000 <= end and end * 100 <= lower * 102 + 100000000)
    exact("WITNESS source_process=alive")
    exact("STOP qclock=success")
    exact("SEAL guest_start_refused=2")
    seal = "SEAL masked=6 jobs=0 main=0 restarts=0"
    exact(seal)
    exact("SYNC orphan b false")
    for _ in range(2):
        exact("RUN observe")
        observation("OBSERVE")
    exact(seal)
    exact("SYNC later b false")
    exact("CLEAN observation_only=1 writes=0 utc=0 gpu=0")
    exact("BOUND5_END rc=0")
    check(next(rows, None) is None)
    # Illustrative pre-incident lower rate -0.503 ppm, including denominator.
    # This figure cannot stand in for a live uncertainty measurement.
    relative_ok = m * 100_000_000_000 <= lo * 102 * 999_999_497
    if lower is not None:
        check(relative_ok)
    return dict(unit=unit, relative_example_ok=relative_ok, silent=silent, lease_ms=700, kernel_ppm=19970, trigger_ns=start,
                exit_ns=end, raw_exit_ns=raw, matched_lower_ns=lower, source_count=count, count=n, mono_ns=m,
                raw_min_ns=lo, raw_max_ns=hi, upper_bound_ok=m * 100 <= lo * 102)


def main(root):
    with Path(__file__).with_name("source-observations.csv").open() as f:
        entries = list(csv.DictReader(f))
    check([int(r["units"]) for r in entries] == list(range(1223, 1230)))
    manifest = {int(r["units"]): r for r in entries}
    output = []
    for n, folder in enumerate(("source", "armed", "armed", "bracket", "bracket", "matched", "matched"), 1223):
        lab = root / ("lab" + folder)
        log = lab / "logs" / f"units{n}.log"
        data = log.read_bytes()
        check(sha256(data).hexdigest() == manifest[n]["log_sha256"])
        result = read(n, data)
        output.append(result)
        edits = [(b"BOUND5_END rc=2", b"BOUND5_END rc=0")] if n == 1223 else [
            (b"PREARM ", b"NONE "), (b"source_process=alive", b"source_process=absent"),
            (b"writes=0", b"writes=1"), (b"lease_ms=700", b"lease_ms=701"),
            (b"lease_ms=700", b"lease_ms=7000"), (b"BOUND5_END rc=0", b"BOUND5_END rc=01"),
            (b"seen=27", b"seen=10"), (b"active n=99", b"active n=2"),
            (b"handshake_ns=", b"handshake_ns=oops"), (b"OPEN packet_bytes=1", b"OPEN packet_bytes=10"),
            (b"freq=-1966080", b"freq=-1966079"), (b"PROBE BASELINE_OK", b"PROBE BASELINE_OK\nPREARM pinned=1 lease_ms=700"),
        ]
        if n >= 1228:
            line, = (r for r in data.splitlines(keepends=True) if r.startswith(b"ALIGNED "))
            edits.append((data, data.replace(line, b"") + line))
        for old, new in edits:
            changed = data.replace(old, new, 1)
            check(changed != data)
            try:
                read(n, changed)
            except ValueError:
                continue
            raise ValueError("mutation accepted")
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
