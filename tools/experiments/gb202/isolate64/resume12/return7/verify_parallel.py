"""Read-only validation of RETURN7. Durations are guest CLOCK_BOOTTIME ns."""
import csv
import hashlib
import json
from pathlib import Path
import re
import sys


def require(ok):
    if not ok:
        raise ValueError("unexpected parallel return record")


def read(unit, data):
    lines = data.decode().splitlines()

    def one(pattern):
        rows = [m for x in lines if (m := re.fullmatch(pattern, x))]
        require(len(rows) == 1)
        return tuple(map(int, rows[0].groups()))

    def exact(value, count=1):
        require(lines.count(value) == count)

    require(1241 <= unit <= 1246)
    early = unit >= 1245
    live = 1243 <= unit <= 1244
    expired = int(unit == 1242)
    require(not any(x.startswith("FAIL ") for x in lines))
    require([x for x in lines if x.startswith("BOUND5_END")] == ["BOUND5_END rc=0"])
    one(r"ACCESS inert=1 ttl_s=125 handle=[1-9]\d*")
    birth, = one(r"ARM local=2 hard_open_s=105 hard_return_s=176 birth=(\d+)")
    exact("TCP cut=1 bytes=65536 exact=1 eof=1 pending=0")
    one(r"\s*ip daddr 127\.0\.0\.1 tcp dport @ports7 tcp flags & \(syn \| ack\) == syn counter "
        r"packets [1-9]\d* bytes [1-9]\d* drop")
    exact("ACCESS revoked=1 removed=1", 1+int(unit == 1244))
    exact("ACCESS delayed_activation=refused absent=1")
    exact("TCP cut=0 bytes=1024 exact=1 eof=1 pending=0", 1+int(live))
    exact("FAULT controller_stopped=1 regulator_killed=1")
    exact("SEAL guest_start_refused=2")
    exact("SEAL masked=6 jobs=0 main=0 restarts=0", 2)
    for stage in ("baseline", "orphan", "after", "later"):
        exact(f"SYNC {stage} b false")
    n, m, lo, hi, wall, boot = one(r"SLOPE active n=(\d+) low=1308753920 high=1308753920 "
                                   r"mono=(\d+) raw_min=(\d+) raw_max=(\d+) wall=(\d+) boot=(\d+)")
    require(hi-lo < 1_000_000)
    require(n > 1 and 6*10**9 <= lo <= hi and abs(m-wall) < 3000000 and abs(m-boot) < 1000000)
    require(lo*1019969 <= m*1000000 <= hi*1019971 and m*100000000000 <= lo*102*999999497)
    pause, = one(r"CONTROL pause_after_check=(\d+)")
    last, revoked = one(r"REVOKE reason=2 last=(\d+) revoke=(\d+)")
    start, finish, delta = one(r"OPEN_CONFIRMED first=(\d+) finish=(\d+) interval_ns=(\d+)")
    require(birth < start < last < pause < revoked and revoked-last >= 700000000)
    require(revoked-birth < 177*10**9 and finish-birth < 125*10**9 and delta == finish-start)
    exact("PROBE BASELINE_OK")
    steps = ["RUN observe", "RUN baseline", "RUN stall" if expired else "RUN restore"]
    steps.extend(["RUN audit"] * (1 + expired))
    require([x for x in lines if x.startswith("RUN ")] == steps)
    exact("PROBE QUARANTINE modes=0x5016")
    exact("PROBE RETURN_OK rate_write=1 exact=1 cancel=0 synced_claim=0 gpu=0")
    exact("RECONCILE separate=1 retry=0 accepted=0", expired)
    exact("PROBE AUDIT_OK write=0 exact=1 synced_claim=0 gpu=0", 1+expired)
    probes = ["OBSERVE", "VIRGIN", "BASE", "IMMEDIATE", "AFTER_RETURN"] + ["FINAL"] * (1 + expired)
    seen = []
    for line in lines:
        if line.startswith(tuple("PROBE " + name + " " for name in probes)):
            sample = re.fullmatch(
                r"PROBE (\w+) tick=10000 freq_scaled=0 net_scaled=0 state=5 flags=0x40 "
                r"phase=0 queue_us=0 maxerror_us=16000000 stamp_span_ns=(\d+) safe=1", line)
            require(sample and int(sample[2]) < 500_000)
            seen.append(sample[1])
    require(seen == probes)
    origin, first, received, deadline = one(
        r"BOUND channel=\d+ child=\d+ frames=2 eof=1 begin=(\d+) first=(\d+) received=(\d+) deadline=(\d+)")
    dispatch, effect, fourth, inner, delivered = one(
        r"EVENT dispatch=(\d+) effect_exit=(\d+) fourth=(\d+) inner=(\d+) delivered=(\d+)")
    rc, reaped, end, outer, blocked, timeout = one(
        r"OUTCOME writer_rc=(\d+) reaped=(\d+) end=(\d+) full_ns=(\d+) blocked=(\d+) expired=(\d+)")
    cutoff, done = one(r"GUARD cutoff=(\d+) read_done=(\d+) spent=1 exact_args=1 syscall_exit=1")
    decision, age, margin, accepted = one(
        r"EXTERNAL decision=(\d+) age_ns=(\d+) margin_ns=(-?\d+) accepted=([01]) effects_seen=1")
    decision2, inspect = one(r"DETACHED decision=(\d+) inspect=(\d+)")
    accepted2, elapsed, full = one(r"JOINT accepted=([01]) ack_lost=0 return_ns=(\d+) full_ns=(\d+)")
    one(r"FINAL elapsed_after_kill_ns=\d+ effects_seen=1 audit_writes=0 cancel=0 old_verified=0 utc=0 gpu=0")
    stamps = one(r"READS n=15 stamps=" + ",".join([r"(\d+)"]*15))
    require(all(a < b for a, b in zip(stamps, stamps[1:])))
    require(revoked < origin < stamps[0] < stamps[2] <= first <= received < dispatch < effect < stamps[9])
    require(stamps[-1] <= fourth <= inner <= delivered <= reaped <= end <= done <= decision < inspect < finish)
    require(accepted == accepted2 == 1-expired and timeout == blocked == expired and rc == 137*expired)
    require(deadline-origin == 1300000000 and decision-origin == elapsed and outer == end-origin)
    require(decision == decision2 and margin == deadline-decision and age == decision-first)
    require((delivered < deadline <= cutoff <= reaped if expired else cutoff == 0 and decision < deadline))
    require(finish < start+full and full < 300*10**9)
    out = dict(unit=unit, accepted=bool(accepted), return_ns=elapsed, margin_ns=margin,
               full_ns=full, external_first_to_decision_ns=decision-stamps[0],
               pause_to_exit_ns=effect-pause, pause_to_decision_ns=decision-pause,
               final_response_ns=finish-start, upper_millippm=(m*10**9+lo-1)//lo-10**9)
    if early:
        pid, phase, last2, wake, sent, ack, request, response = one(
            r"EARLY pid=(\d+) phase=(\d+) reason=2 last=(\d+) revoke=(\d+) send=(\d+) ack=(\d+) "
            r"request=(\d+) response=(\d+)")
        exact(f"EARLY_ARM pid={pid} net_admin_only=1 no_new_privs=1 filter=1")
        for prefix in ("OPENER", "AFTER"):
            exact(f"{prefix} pid={pid} sealed=1 alive=1 pending=1")
        require(pid > 1 and phase == unit-1245 and not any(x.startswith("OPEN_ERROR") for x in lines))
        left, right = one(r"FAULT bracket_start=(\d+) bracket_end=(\d+)")
        stop, = one(r"PAUSE clock_stop=(\d+)")
        cont, = one(r"RESUME clock_cont=(\d+)")
        require(pause < left < right < stop < min(wake, revoked) <= max(wake, revoked) < cont < origin)
        require(wake < sent < ack < request < response < finish and inspect < response)
        if phase:
            require(ack < cont and request < cont and response-request >= 4200000000)
        else:
            require(inspect < sent and sent-wake >= 4200000000)
        out["from_regulator_fault_ns"] = {
            "delete_syscall_and_ack": [sent-right, ack-left], "response": [response-right, response-left],
            "rate_syscall": [dispatch-right, effect-left], "decision": [decision-right, decision-left],
            "independent_confirmation_complete": [finish-right, finish-left]}
        out["revoke_to_confirmation_ns"] = finish-wake
    elif live:
        pid, last2, wake, absence, response = one(
            r"AUTONOMOUS pid=(\d+) reason=2 last=(\d+) revoke=(\d+) absent=(\d+) reply=(\d+)")
        for prefix in ("REPORTER", "AFTER"):
            exact(f"{prefix} pid={pid} sealed=1 alive=1 ack=held")
        require(pid > 1 and wake < absence < response < origin)
        out["pause_to_response_ns"] = response-pause
    else:
        last2, wake = one(r"NO_RECEIPT reason=2 last=(\d+) revoke=(\d+)")
        exact("DETACHED reaped=1 access_result_read=0")
        require(wake < origin)
    require(last2 == last and wake-last >= 700000000 and 0 < finish-wake < 19*10**9)
    if unit == 1244:
        left, right = one(r"FAULT bracket_start=(\d+) bracket_end=(\d+)")
        stop, = one(r"PAUSE clock_stop=(\d+)")
        cont, = one(r"RESUME clock_cont=(\d+)")
        cmd, seen, reply = one(r"REOPEN command=(\d+) confirmed=(\d+) response=(\d+)")
        require(pause < left < right < stop < min(wake, revoked) and wake < cmd < seen < reply < cont < origin)
        require((seen, reply) == (absence, response))
        out["from_regulator_fault_ns"] = {
            "absence_check": [seen-right, seen-left], "response": [reply-right, reply-left],
            "rate_syscall": [dispatch-right, effect-left], "exit": [effect-right, effect-left],
            "fourth": [fourth-right, fourth-left], "decision": [decision-right, decision-left]}
    return out


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main(root, early=False):
    base = Path(__file__).parent
    with (base/("early.csv" if early else "parallel.csv")).open() as f:
        rows = list(csv.DictReader(f))
    require([int(r["unit"]) for r in rows] == ([1245, 1246] if early else list(range(1241, 1245))))
    out = []
    for row in rows:
        unit = int(row["unit"])
        files = {}
        for ext in ("files", "inputs", "parts", "log"):
            data = (root/"logs"/f"units{unit}.{ext}").read_bytes()
            require(hashlib.sha256(data).hexdigest() == row[ext])
            files[ext] = data
        image = f"images/units{unit}.cpio"
        require(files["inputs"].decode().split() == [row["image"], image] and digest(root/image) == row["image"])
        sources = ["stage.py", "detach.py"]
        if unit >= 1243:
            sources.extend(["independent.py", "reporter.c", "identity.h"])
        if unit >= 1244:
            sources.append("timing.py")
        if early:
            sources.extend(["early.h", "early.py"])
        for src in sources:
            require(f"{digest(base/src)}  resume12/return7/{src}" in files["parts"].decode().splitlines())
        out.append(read(unit, files["log"]))
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    require(len(sys.argv) == 2 or (len(sys.argv) == 3 and sys.argv[2] == "--early"))
    main(Path(sys.argv[1]), len(sys.argv) == 3)
