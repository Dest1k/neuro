"""Offline RETURN7 check. No operation on clocks, traffic or processes."""
import csv
import hashlib
import json
from pathlib import Path
import re
import sys


def require(ok):
    if not ok:
        raise ValueError("unexpected RETURN7 record")


def read(unit, data):
    lines = data.decode().splitlines()

    def one(pattern):
        rows = [m for x in lines if (m := re.fullmatch(pattern, x))]
        require(len(rows) == 1)
        return tuple(map(int, rows[0].groups()))

    def exact(value, count=1):
        require(lines.count(value) == count)

    # These are the six closed cases only. Check both the sequence of
    # operations and the kernel observations, independently of the manifest.
    require(unit in range(1235, 1241))
    failed = unit in (1237, 1239)
    exact(f"BRANCH clean={int(unit <= 1236)} loss={int(unit == 1236)}")
    exact("CASE fresh")
    steps = ["RUN observe", "RUN baseline"]
    if unit <= 1236:
        steps += ["RUN observe"] * (unit - 1234)
    elif unit >= 1238:
        steps += ["RUN restore", "RUN audit"] + ["RUN audit"] * (unit == 1240)
    require([x for x in lines if x.startswith("RUN ")] == steps)
    probes = ["OBSERVE", "VIRGIN", "BASE"] + ["OBSERVE"] * (steps.count("RUN observe") - 1)
    if unit >= 1238:
        probes += ["IMMEDIATE", "AFTER_RETURN"] + ["FINAL"] * steps.count("RUN audit")
    seen = []
    for line in lines:
        if line.startswith(("PROBE OBSERVE ", "PROBE VIRGIN ", "PROBE BASE ",
                            "PROBE IMMEDIATE ", "PROBE AFTER_RETURN ", "PROBE FINAL ")):
            sample = re.fullmatch(
                r"PROBE (\w+) tick=10000 freq_scaled=0 net_scaled=0 state=5 flags=0x40 "
                r"phase=0 queue_us=0 maxerror_us=16000000 stamp_span_ns=(\d+) safe=1", line)
            require(sample and int(sample[2]) < 500_000)
            seen.append(sample[1])
    require(seen == probes)
    one(r"ACCESS inert=1 ttl_s=125 handle=[1-9][0-9]*")
    require([x for x in lines if x.startswith("BOUND5_END")] ==
            ["BOUND5_END rc=2" if failed else "BOUND5_END rc=0"])
    require(sum(s.startswith("FAIL ") for s in lines) == int(unit == 1237))
    exact("PROBE BASELINE_OK")
    out = dict(unit=unit, rc=2 if failed else 0)
    if unit != 1237:
        exact("ACCESS revoked=1 removed=1")
        exact("ACCESS delayed_activation=refused absent=1")
    if unit == 1235:
        exact("BOOT normal_cap=2000 predicate=closed fast_pid=0 runtime_fast=absent")
        return out
    birth, = one(r"ARM local=2 hard_open_s=105 hard_return_s=176 birth=(\d+)")
    exact("TCP cut=1 bytes=65536 exact=1 eof=1 pending=0")
    one(r"\s*ip daddr 127\.0\.0\.1 tcp dport @ports7 tcp flags & \(syn \| ack\) == syn counter "
        r"packets [1-9]\d* bytes [1-9]\d* drop")
    n, m, lo, hi, wall, boot = one(r"SLOPE active n=(\d+) low=1308753920 high=1308753920 "
                                   r"mono=(\d+) raw_min=(\d+) raw_max=(\d+) wall=(\d+) boot=(\d+)")
    require(hi-lo < 1_000_000)
    require(n > 1 and (2 if unit < 1238 else 6)*10**9 <= lo <= hi and
            abs(m-wall) < 3000000 and abs(m-boot) < 1000000)
    require(lo*1019969 <= m*1000000 <= hi*1019971)
    out.update(samples=n, upper_millippm=(m*10**9+lo-1)//lo-10**9)
    if unit == 1237:
        exact("FAIL supervisor.c:97 errno=11 dm*1000000<=(b.a-a.close)*1020000")
        require(out["upper_millippm"] > 20000000)
        require(not any(x.startswith(("RUN restore", "ACCESS revoked=", "RELEASE ", "JOINT ")) for x in lines))
        return out
    require(m*100000000000 <= lo*102*999999497)
    a, la, ra, done = one(r"RELEASE reason=(\d+) last=(\d+) revoke=(\d+) absent=(\d+)")
    b, lb, rb = one(r"REVOKE reason=(\d+) last=(\d+) revoke=(\d+)")
    start, end, delta = one(r"OPEN_CONFIRMED first=(\d+) finish=(\d+) interval_ns=(\d+)")
    require(a == b == (1 if unit == 1236 else 2) and la == lb)
    require(birth < start < la < ra < done < end and lb < rb < end and delta == end-start)
    require(0 < done-ra < 19*10**9 and end-birth < 125*10**9 and rb-birth < 177*10**9)
    require((min(ra, rb)-la >= 700000000) == (a == 2))
    exact("TCP cut=0 bytes=1024 exact=1 eof=1 pending=0")
    exact("SEAL masked=6 jobs=0 main=0 restarts=0", 2)
    exact("SYNC orphan b false")
    exact("SYNC later b false")
    out.update(open_ns=delta, removal_ns=done-ra, release_ns=ra-la, revoke_ns=rb-lb)
    if unit == 1236:
        exact("CLEAN observation_only=1 writes=0 utc=0 gpu=0")
        exact("RUN restore", 0)
        return out
    exact("FAULT controller_stopped=1 regulator_killed=1")
    late, = one(r"CONTROL late_delivery=-1,-1 delay_ns=(\d+)")
    require(late >= 600000000)
    exact("CLIENT loss_before_timer=1 relay_rc=41")
    exact("PROBE RETURN_OK rate_write=1 exact=1 cancel=0 synced_claim=0 gpu=0")
    exact("RUN restore")
    exact("PROBE QUARANTINE modes=0x5016")
    read_done, = one(r"GUARD cutoff=0 read_done=(\d+) spent=1 exact_args=1 syscall_exit=1")
    frames, origin, first, received, deadline = one(
        r"BOUND channel=\d+ child=\d+ frames=(\d+) eof=1 begin=(\d+) first=(\d+) received=(\d+) deadline=(\d+)")
    decision, age, margin, accepted = one(
        r"EXTERNAL decision=(\d+) age_ns=(\d+) margin_ns=(\d+) accepted=([01]) effects_seen=1")
    accepted2, lost, elapsed, full = one(r"JOINT accepted=([01]) ack_lost=([01]) return_ns=(\d+) full_ns=(\d+)")
    require(accepted == accepted2 == int(unit != 1240) and lost == int(unit >= 1239))
    require(frames == 1+accepted and deadline-origin == 1300000000 and decision-origin == elapsed)
    require(origin < first <= received < decision < deadline and margin == deadline-decision and age == decision-first)
    require(full < 300*10**9 and origin > end and start+full > decision)
    exact("RECONCILE separate=1 retry=0 accepted=0", 1-accepted)
    exact("PROBE AUDIT_OK write=0 exact=1 synced_claim=0 gpu=0", 2-accepted)
    one(r"FINAL elapsed_after_kill_ns=\d+ effects_seen=1 audit_writes=0 cancel=0 old_verified=0 utc=0 gpu=0")
    rc, reaped, writer_end, duration = one(
        r"OUTCOME writer_rc=(\d+) reaped=(\d+) end=(\d+) full_ns=(\d+) blocked=0 expired=0")
    dispatch, effect, fourth, inner, delivered = one(
        r"EVENT dispatch=(\d+) effect_exit=(\d+) fourth=(\d+) inner=(\d+) delivered=(\d+)")
    require(received <= dispatch <= effect <= reaped <= writer_end <= read_done <= decision)
    require(duration == writer_end - origin)
    if unit == 1240:
        require(rc == 74 and fourth == inner == delivered == 0)
    else:
        require(rc == 0 and effect <= fourth <= inner <= delivered <= writer_end)
    out.update(accepted=bool(accepted), return_ns=elapsed, margin_ns=margin, full_ns=full)
    return out


def main(root):
    out = []
    with Path(__file__).with_name("manifest.csv").open() as f:
        rows = list(csv.DictReader(f))
    require([int(r["unit"]) for r in rows] == list(range(1235, 1241)))
    require([r["case"] for r in rows] == ["boot", "disconnect", "overdue", "overdue", "lostack", "lostack"])
    for row in rows:
        unit = int(row["unit"])
        files = {}
        for ext in ("files", "inputs", "parts", "log"):
            data = (root/"logs"/f"units{unit}.{ext}").read_bytes()
            require(hashlib.sha256(data).hexdigest() == row[ext])
            files[ext] = data
        require(files["inputs"].decode().split() == [row["image"], f"images/units{unit}.cpio"])
        require(row["stage"] + "  resume12/return7/stage.py" in files["parts"].decode().splitlines())
        log = files["log"]
        out.append(read(unit, log))
        # Exercise the parser directly, without relying on SHA failures.
        changes = [(b"PROBE BASELINE_OK", b"BASELINE_SKIPPED"),
                   (b"PROBE VIRGIN tick=10000", b"PROBE VIRGIN tick=10200"),
                   (b"RUN baseline", b"RUN restore"), (b"ttl_s=125", b"ttl_s=126")]
        if unit >= 1238:
            changes += [(b"rate_write=1", b"rate_write=2"),
                        (b"PROBE FINAL tick=10000", b"PROBE FINAL tick=10200"),
                        (b"RUN audit", b"RUN restore2"),
                        (b"writer_rc=", b"writer_rc=1"),
                        (b"spent=1", b"spent=0"), (b"effects_seen=1", b"effects_seen=2")]
        for old, new in changes:
            changed = log.replace(old, new, 1)
            require(log != changed)
            try:
                read(unit, changed)
            except ValueError:
                continue
            raise ValueError(f"{unit}: accepted a modified observation")
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
