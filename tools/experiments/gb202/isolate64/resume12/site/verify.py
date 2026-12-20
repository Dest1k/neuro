"""Offline RETURN7 timing audit. Input is a pair of existing private archives."""
import csv
import hashlib
import json
from pathlib import Path
import re
import runpy
import sys

BASE = Path(__file__).parent
math = runpy.run_path(str(BASE/"bounds.py"))
observed, ordered = math["observed"], math["ordered"]
TTL = math["TTL"]
STAGES = ("preseal", "before_slew", "refusal", "terminal", "order", "lease250", "eof", "early_loss")


def need(value):
    if not value:
        raise ValueError("unverified sequence")


def read(unit, text):
    lines = text.splitlines()

    def one(pattern):
        hits = [m for x in lines if (m := re.fullmatch(pattern, x))]
        need(len(hits) == 1)
        return tuple(map(int, hits[0].groups()))

    def exact(item, count=1):
        need(lines.count(item) == count)

    def delayed_response(last):
        pid, same, opened, tx, ack, req, reply = one(
            r"EARLY pid=(\d+) phase=1 reason=2 last=(\d+) revoke=(\d+) send=(\d+) ack=(\d+) request=(\d+) response=(\d+)")
        exact(f"EARLY_ARM pid={pid} net_admin_only=1 no_new_privs=1 filter=1")
        ordered(last, opened, tx, ack, req, reply)
        lease = 250000000 if unit >= 1252 else 700000000
        need(pid > 1 and same == last and opened-last >= lease)
        need(reply-req >= 4200000000 and reply-opened < 19*10**9)
        return pid, opened, req, reply

    result = dict(unit=unit, site_qualified=False)
    if unit >= 1247:
        exact("PROBE BASELINE_OK")
        birth, = one(r"ARM local=2 hard_open_s=105 hard_return_s=176 birth=(\d+)")
        one(r"ACCESS inert=1 ttl_s=125 handle=[1-9]\d*")
        exact("TCP cut=1 bytes=65536 exact=1 eof=1 pending=0")
        a, b = one(r"PREPARE mask_begin=(\d+) mask_end=(\d+) same=1")
        ordered(a, b)
        result["mask_ns"] = b-a
        if unit >= 1248:
            exact("MASK_AT_BASE before=10000 after=10000")
        if unit != 1252:
            need(one(r"BOUND5_END rc=(\d+)") == (0 if unit == 1254 else 2,))
        if unit in (1247, 1248, 1249, 1252, 1253):
            need(not any(x.startswith(("RUN restore", "GUARD ", "EVENT ", "JOINT ")) for x in lines))
            if unit in (1247, 1248):
                one(r"FAIL supervisor.c:\d+ errno=\d+ p.b>=p.close&&p.close>=p.a&&p.b-p.a<500000")
                if unit == 1248:
                    first, second, span = one(r"RAW_REFUSED first=(\d+) second=(\d+) span=(\d+)")
                    need(span == first+second and span >= 500000)
                    result["raw_span_ns"] = span
                return dict(result, outcome="raw_rejected")
            if unit == 1249:
                one(r"LIMIT revoked=0 exit=\d+ already_gone=0 last_age=\d+")
                one(r"FAIL supervisor.c:\d+ errno=\d+ vanished&&.*")
                return dict(result, outcome="exit_race")
            if unit == 1252:
                last, revoke = one(r"REVOKE reason=2 last=(\d+) revoke=(\d+)")
                stop, = one(r"PAUSE clock_stop=(\d+)")
                one(r"qemu-system-x86_64: terminating on signal 15 from pid \d+ \(timeout\)")
                need(not any(x.startswith(("RESUME ", "BOUND5_END ", "OPEN_CONFIRMED ")) for x in lines))
                # This is the opener's own response. The separate access check
                # and the clock return are both missing in the timed-out guest.
                _, _, _, reply = delayed_response(last)
                need(revoke-last >= 250000000 and revoke < stop < reply)
                return dict(result, outcome="timeout", revoke_before_pause_ns=stop-revoke)
            one(r"CONTROLLER refused line=\d+ errno=111")
            one(r"FAIL supervisor.c:\d+ errno=\d+ poll\(&gone,1,450\).*")
            return dict(result, outcome="lost_before_injection")

    last, alarm = one(r"REVOKE reason=2 last=(\d+) revoke=(\d+)")
    frames, begin, first, received, deadline = one(
        r"BOUND channel=\d+ child=\d+ frames=(\d+) eof=1 begin=(\d+) first=(\d+) received=(\d+) deadline=(\d+)")
    send, exit_at, fourth, inner, delivered = one(
        r"EVENT dispatch=(\d+) effect_exit=(\d+) fourth=(\d+) inner=(\d+) delivered=(\d+)")
    decision, age, margin, yes = one(
        r"EXTERNAL decision=(\d+) age_ns=(\d+) margin_ns=(-?\d+) accepted=([01]) effects_seen=1")
    yes2, lost, elapsed, full = one(r"JOINT accepted=(\d+) ack_lost=(\d+) return_ns=(\d+) full_ns=(\d+)")
    need(yes == yes2 and decision-begin == elapsed and decision-first == age)
    need(margin == deadline-decision and deadline-begin == TTL and first <= received < send)
    need(not yes or (elapsed < TTL and frames == 2 and exit_at < fourth <= inner <= delivered < decision))
    result.update(observed(last, alarm, send, exit_at, begin, first, decision))
    result.update(local_accept=bool(yes), outcome="prior" if unit < 1247 else "protective_only")
    if unit < 1247:
        need(result["exceeds_even_at_entry"])
        return result

    need(not lost and yes == int(unit == 1254))
    need(frames == 1+yes)
    if not yes:
        need(fourth == inner == delivered == 0)
    need(not any(x.startswith(("FAIL ", "PREFAULT ", "OPEN_ERROR ")) for x in lines))
    need(alarm-last >= (250000000 if unit == 1254 else 700000000))
    need([x for x in lines if x.startswith("RUN ")] ==
         ["RUN observe", "RUN baseline", "RUN restore"] + ["RUN audit"] * (2-yes))
    exact("PINNED first=1 exited=1 signals_from_guard=0")
    exact("SEAL masked=6 jobs=0 main=0 restarts=0", 2)
    exact("SEAL guest_start_refused=2")
    exact("RUN restore")
    exact("RUN audit", 2-yes)
    exact("RECONCILE separate=1 retry=0 accepted=0", 1-yes)
    exact("PROBE AUDIT_OK write=0 exact=1 synced_claim=0 gpu=0", 2-yes)
    exact(f"REFUSAL_END eligible=0 returned={yes}")
    one(r"FINAL elapsed_after_kill_ns=\d+ effects_seen=1 audit_writes=0 cancel=0 old_verified=0 utc=0 gpu=0")
    finals = [s for s in lines if s.startswith("PROBE FINAL ")]
    need(len(finals) == 2-yes)
    for s in finals:
        m = re.fullmatch(r"PROBE FINAL tick=10000 freq_scaled=0 net_scaled=0 state=5 flags=0x40 "
                         r"phase=0 queue_us=0 maxerror_us=16000000 stamp_span_ns=(\d+) safe=1", s)
        need(m and int(m[1]) < 500000)
    exact("ACCESS revoked=1 removed=1")
    exact("ACCESS delayed_activation=refused absent=1")
    exact("TCP cut=0 bytes=1024 exact=1 eof=1 pending=0")
    _, fault = one(r"REFUSAL accepted=0 retry=0 observed=(\d+) delta=(\d+)")
    need(fault >= 500000)
    l, r = one(r"FAULT bracket_start=(\d+) bracket_end=(\d+)")
    start, stopped, checked, done = one(r"CHECKS begin=(\d+) stopped=(\d+) checked=(\d+) done=(\d+)")
    ordered(last, l, r, alarm, start, stopped, checked, done, begin)
    cut, complete = one(r"GUARD cutoff=(\d+) read_done=(\d+) spent=1 exact_args=1 syscall_exit=1")
    rc, reaped, end, outer, blocked, expired = one(
        r"OUTCOME writer_rc=(\d+) reaped=(\d+) end=(\d+) full_ns=(\d+) blocked=(\d+) expired=(\d+)")
    need(outer == end-begin and reaped <= end <= complete <= decision and expired == blocked == 1-yes)
    need(rc == (0 if yes else 137) and (cut == 0 if yes else deadline <= cut <= reaped))
    pid, opened, req, reply = delayed_response(last)
    exact(f"OPENER pid={pid} sealed=1 alive=1 pending=1")
    exact(f"AFTER pid={pid} sealed=1 alive=1 pending=1")
    t, finish, interval = one(r"OPEN_CONFIRMED first=(\d+) finish=(\d+) interval_ns=(\d+)")
    ordered(birth, t, last, opened, req, decision, reply, finish)
    need(interval == finish-t and interval < full < 300*10**9 and finish-opened < 19*10**9)
    result.update(fault_to_effect_ns=[send-r, exit_at-l], fault_to_access_ns=[finish-r, finish-l],
                  access_ns=finish-opened, full_ns=full, services_ns=done-start)
    if unit == 1254:
        exact("CANCEL lease_ns=250000000 persistent=1")
        reaped, eof = one(r"JOIN alarm_reaped=(\d+) eof=(\d+)")
        again, = one(r"JOIN repeated=(\d+)")
        ordered(alarm, reaped, eof, start, stopped, again, checked)
        exact("PROBE QUARANTINE modes=0x5016")
        exact("PROBE RETURN_OK rate_write=1 exact=1 cancel=0 synced_claim=0 gpu=0")
        post, = one(r"PROBE POST mono_ns=(\d+) wall_minus_mono_ns=-?\d+ boot_minus_mono_ns=-?\d+ mono_minus_raw_ns=-?\d+")
        stamps = one("READS n=15 stamps=" + ",".join([r"(\d+)"]*15))
        ordered(*stamps)
        need(begin < stamps[0] < first < stamps[8] < send < exit_at < stamps[9] < stamps[-1] <= fourth)
        need(post >= 1050000000 and exit_at-last < TTL and alarm-last >= 250000000)
    return result


def digest(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def verify(old, new):
    with (BASE/"series.csv").open() as f:
        rows = list(csv.DictReader(f))
    need([int(r["id"]) for r in rows] == list(range(1238, 1255)))
    out = []
    for row in rows:
        unit = int(row["id"])
        root = old if unit < 1247 else new
        stem = root/"logs"/f"units{unit}"
        for ext in ("files", "inputs", "parts", "log"):
            need(digest(stem.with_suffix("."+ext)) == row[ext])
        image = f"images/units{unit}.cpio"
        need(stem.with_suffix(".inputs").read_text().split() == [row["image"], image])
        need(digest(root/image) == row["image"])
        parts = stem.with_suffix(".parts").read_text().splitlines()
        for stage in STAGES[:max(unit-1246, 0)]:
            sha = digest(BASE/(stage+".py"))
            need(f"{sha}  resume12/site/{stage}.py" in parts)
        out.append(read(unit, stem.with_suffix(".log").read_text()))
    return out


if __name__ == "__main__":
    print(json.dumps(verify(*map(Path, sys.argv[1:])), indent=2))
