"""Check isolated microsecond CLOCKBOUND logs offline. No live authorization."""

import argparse
import hashlib
import json
import re
from pathlib import Path

TTL = 1_300_000_000


def require(ok, why):
    if not ok:
        raise ValueError(why)


UNITS = {
    1217: "a2d3a18cfddf861c0645e8384cd8392c4b17323532560206d791dc4cd6706e9c",
    1218: "0a715b771c5e5926754ba6497fddfff5f756da132fc477bf2d6eb13982c886dc",
    1219: "74db1cb8dd22d95ba2c34aebe1674d3b822915265f92642f18b7ddf50476f486",
}


def verify(data, unit):
    require(unit in UNITS, "unknown unit")
    text = re.sub(r"\r{1,2}\n", "\n", data.decode())
    require("\r" not in text and "\0" not in text, "unexpected control byte")
    for marker in ("systemd 255.4-1ubuntu8.18 running in system mode",
                   "Detected virtualization qemu.", "Detected architecture x86-64.",
                   "qclock.service: Deactivated successfully.", "reboot: Power down"):
        require(text.count(marker) == 1, marker)
    for marker in ("chronyd version 4.5 starting", "Selected source FAKE", "chronyd exiting"):
        require(text.count(marker) == 1 + (unit == 1218), marker)
    require(text.count("FAIL ") == (unit == 1217), "unexpected error")
    require(not any(x in text for x in ("Could not", "panic", "CONTROLLER refused", "INVALID ")),
            "guest error")
    require(text.index("BOUND5_END") < text.index("reboot: Power down"), "powerdown order")
    prefixes = (
        "BRANCH", "STOP", "START", "FAIL", "STOCK", "SLOPE", "END",
        "PASSBACK", "HANDOVER", "NORMAL",
        "GUEST",
        "CASE",
        "RUN",
        "SYNC",
        "LOSS",
        "PROBE",
        "PENDING",
        "SEAL",
        "FENCE",
        "CLEAR",
        "BLOCK",
        "TRACE",
        "OUTCOME",
        "FINAL",
        "QUAL3_END",
        "BOUND",
        "BOUND5_END",
        "LINK",
        "EVENT",
        "GUARD",
        "EXTERNAL",
        "READS",
        "RATE",
        "RECONCILE",
        "UNCERTAIN",
    )
    rows = []
    for line in reversed(text.splitlines()):
        words = line.split(maxsplit=1)
        if words and words[0] in prefixes:
            rows.append(line)

    def pending(prefix):
        return bool(rows and rows[-1].startswith(prefix))

    def expect(pattern):
        found = re.fullmatch(pattern, rows.pop() if rows else "", flags=re.ASCII)
        require(found, "expected " + pattern)
        return found.groups()

    def nums(pattern):
        fields = expect(pattern)
        values = tuple(map(int, fields))
        for n, s in zip(values, fields):
            require(str(n) == s and abs(n) < 2**63, "number")
        return values

    spans = []
    errors = {}

    def sample(name, stale=False):
        status = "state=0 flags=0x0" if stale else "state=5 flags=0x40"
        error, span = nums(
            rf"PROBE {name} tick=10000 freq_scaled=0 net_scaled=0 {status} "
            r"phase=0 queue_us=0 maxerror_us=(\d+) stamp_span_ns=(\d+) safe=1"
        )
        require((0 < error < 16000000 if stale else error == 16000000), name)
        require(span < 500000, "stamp span")
        spans.append(span)
        if stale:
            errors[name] = error

    def delta(name):
        mono, wall, boot, raw = nums(
            rf"PROBE {name} mono_ns=(\d+) wall_minus_mono_ns=(-?\d+) boot_minus_mono_ns=(-?\d+) mono_minus_raw_ns=(-?\d+)"
        )
        require(0 < mono and abs(wall) < 3000000 and abs(boot) < 1000000, name)
        require(mono + wall > 0 and mono + boot > 0, name)
        require(0 < mono - raw < 3600 * 10**9, name)
        require(-100 * (mono - raw) - 10**12 <= raw * 1000000 <=
                20000 * (mono - raw) + 10**12, name)
        if name != "BASE_TO_EXIT":
            require(abs(raw) < 1000000, "residual gain after clean exit")
        if name != "BASE_TO_EXIT":
            require(max(mono, mono + boot) < TTL, name)
        if name == "POST":
            require(mono >= 10**9, "post monotonic")
        return mono + boot, mono + wall

    (clocksource,) = expect(r"GUEST 6\.8\.0-155-generic (tsc|tsc-early) lo")
    expect("BRANCH clean=0 loss=0")
    stall = unit == 1219
    case = "stall" if stall else "fresh"
    expect("CASE " + case)
    expect("SYNC baseline b false")
    expect("RUN observe")
    sample("OBSERVE")
    expect("RUN baseline")
    sample("VIRGIN")
    sample("BASE")
    expect("PROBE BASELINE_OK")
    while pending("RATE rc=5 tick=10000 "):
        expect("RATE rc=5 tick=10000 freq=0 status=0x40 err=16000000")
    (rate_error,) = nums(r"RATE rc=0 tick=10200 freq=-1966080 status=0x0 err=(\d+)")
    require(0 < rate_error < 16000000, "fast maxerror")
    count_fast, mono, raw_min, raw_max, wall, boot = nums(
        r"SLOPE active n=(\d+) low=1308753920 high=1308753920 "
        r"mono=(\d+) raw_min=(\d+) raw_max=(\d+) wall=(\d+) boot=(\d+)"
    )
    require(count_fast > 1 and 2_000_000_000 <= raw_min <= raw_max, "slope duration")
    require(abs(wall - mono) < 3000000 and abs(boot - mono) < 1000000, "slope clocks")
    require(raw_min * 1019969 <= mono * 1000000 <= raw_max * 1019971, "fast slope")
    require(mono * 1000000 <= raw_min * 1020000, "fast upper limit")
    expect("LOSS controller=gone")
    expect("STOP qclock=success")
    expect("SEAL guest_start_refused=2")
    seal = "SEAL masked=6 jobs=0 main=0 restarts=0"
    expect(seal)
    expect("SYNC orphan b true")
    expect("RUN stall" if stall else "RUN restore")
    sample("FIRST", stale=True)
    sample("AFTER_EXIT", stale=True)
    delta("BASE_TO_EXIT")
    expect("PROBE QUARANTINE modes=0x1014")
    sample("IMMEDIATE")
    sample("AFTER_RETURN")
    post, post_wall = delta("POST")
    four, _ = delta("FOUR")
    (inside,) = nums(r"PROBE DECISION delta_ns=(\d+)")
    require(10**9 <= post < four <= inside < TTL, "inner sequence")
    expect("PROBE RETURN_OK rate_write=0 exact=1 cancel=0 synced_claim=0 gpu=0")
    link = nums(
        r"LINK child=(\d+) channel=(\d+) first=(\d+) fourth=(\d+) inner=(\d+) wall_step_s=([1-9]\d*)"
    )
    # The writer truncates each REALTIME stamp to seconds before subtraction.
    seconds, fraction = divmod(post_wall, 10**9)
    require(seconds <= link[5] <= seconds + bool(fraction), "wall step vs POST")
    channel, pid, frames, begin, first, received, deadline = nums(
        r"BOUND channel=(\d+) child=(\d+) frames=(\d+) eof=1 begin=(\d+) first=(\d+) received=(\d+) deadline=(\d+)"
    )
    entry, effect, fourth, inner, delivered = nums(
        r"EVENT dispatch=(\d+) effect_exit=(\d+) fourth=(\d+) inner=(\d+) delivered=(\d+)"
    )
    rc, reaped, end, full, blocked, expired = nums(
        r"OUTCOME writer_rc=(0|137) reaped=(\d+) end=(\d+) full_ns=(\d+) blocked=([01]) expired=([01])"
    )
    cutoff, read_done = nums(
        r"GUARD cutoff=(\d+) read_done=(\d+) spent=1 exact_args=1 syscall_exit=1"
    )
    decision, age, margin, accepted = nums(
        r"EXTERNAL decision=(\d+) age_ns=(\d+) margin_ns=(-?\d+) accepted=([01]) effects_seen=1"
    )
    count, stamps = expect(
        r"READS n=([0-9]|1[0-5]) stamps=((?:[1-9]\d*(?:,[1-9]\d*){0,14})?)"
    )
    reads = list(map(int, stamps.split(","))) if stamps else []
    require(len(reads) == int(count), "read count")
    require(len(reads) == 15 and frames == 2 and pid > 1 and channel > 0, "incomplete trace")
    require(all(a < b for a, b in zip(reads, reads[1:])), "read order")
    require(0 < begin < first <= received <= entry < effect < deadline, "dispatch")
    require(received < begin + TTL and first + TTL == deadline, "absolute deadline")
    require(
        begin < reads[0] and reads[2] < first < reads[3] and reads[8] < entry,
        "pre-write order",
    )
    require(all(effect < stamp < reaped for stamp in reads[9:]), "post-write order")
    require(effect < reaped <= end <= read_done <= decision, "exit order")
    stopped = rc == 137
    if stopped:
        require(blocked == expired == 1 and deadline <= cutoff <= reaped, "timeout order")
        require(reads[-1] < cutoff, "reads after cutoff")
    else:
        require(blocked == expired == cutoff == 0 and not stall, "unexpected exit")
    require(
        full == end - begin and age == decision - first and margin == deadline - decision,
        "ages",
    )
    require(accepted == int(decision < deadline and not stopped), "external decision")
    require(stopped == stall and accepted == int(not stall), "unexpected return")
    require((decision - reads[0] < TTL) == bool(accepted), "first read age")
    require(
        link[:5] == (pid, channel, first, fourth, inner),
        "different child or samples",
    )
    require(
        effect < reads[11] < fourth - post < reads[12] < reads[14] < fourth,
        "sample order",
    )
    require(
        fourth <= inner <= delivered <= read_done and inner < reaped,
        "delivery order",
    )
    if stall or accepted:
        require(delivered < deadline, "late delivery")
    require(fourth - first == four and inner - first == inside, "inner origin")

    def audit():
        expect("RUN audit")
        sample("FINAL")
        elapsed, _ = delta("AUDIT")
        expect("PROBE AUDIT_OK write=0 exact=1 synced_claim=0 gpu=0")
        return elapsed

    audits = []
    if not accepted:
        audits.append(audit())
        expect("RECONCILE separate=1 retry=0 accepted=0")
    expect("SYNC after b false")
    expect(seal)
    audits.append(audit())
    expect("SYNC later b false")
    (total,) = nums(
        r"FINAL elapsed_after_kill_ns=(\d+) effects_seen=1 audit_writes=0 cancel=0 old_verified=0 utc=0 gpu=0"
    )
    require(
        total > max(10**10, decision - begin + sum(audits[:-1])) + audits[-1],
        "audit order",
    )
    remaining = receipt = None
    normal = []
    result = "stall_no_handover"
    if not stall:
        (remaining,) = nums(r"HANDOVER remaining_ns=(\d+)")
        require(500000000 < remaining < 950000000, "handover residual")
    if unit == 1217:
        expect(r"FAIL supervisor\.c:18 errno=11 waitpid\(p,&s,0\)==p&&s==0")
        result = "handover_unconfirmed"
    elif unit == 1218:
        expect("START immediate=0")
        expect("STOCK one_use=1 cap=2000 runtime_fast=absent")
        (receipt,) = nums(r"START receipt_age_ns=(\d+)")
        require(0 < receipt < TTL, "receipt check age")
        require(text.index("NORMAL n=15 ") < text.rindex("Selected source FAKE")
                < text.index("NORMAL n=16 "), "source order")
        while pending("NORMAL "):
            n, tick, freq, scaled = nums(
                r"NORMAL n=(\d+) tick=(\d+) freq=(-?\d+) scaled=(-?\d+)"
            )
            require(n == len(normal) + 1 and tick == (10000 if n <= 15 else 10020),
                    "sample sequence")
            require(abs(freq) <= 500 * 65536 and scaled == (tick - 10000) * 6553600 + freq,
                    "stock frequency")
            require(scaled == 0 if n <= 15 else 1899 * 65536 <= scaled <= 2000 * 65536,
                    "stock outside observed limit")
            normal.append((tick, freq, scaled))
        require(len(normal) == 26, "stock count")
        expect("END stock=stopped test_only=1")
        expect("PASSBACK active=1 old_verified=0 utc=0 gpu=0")
        result = "stock_observed_then_stopped"
    expect("BOUND5_END rc=2" if unit == 1217 else "BOUND5_END rc=0")
    require(not rows, "extra records")
    report = {
        "case": case,
        "log_sha256": hashlib.sha256(data).hexdigest(),
        "process_start_ns": begin,
        "process_end_ns": end,
        "process_duration_ns": full,
        "first_ns": first,
        "deadline_ns": deadline,
        "external_ns": decision,
        "from_first_ns": {
            "received": received - first,
            "dispatch": entry - first,
            "effect_exit": effect - first,
            "fourth": fourth - first,
            "inner": inner - first,
            "delivered": delivered - first,
            "cutoff": cutoff - first if stopped else None,
            "reaped": reaped - first,
            "read_done": read_done - first,
            "decision": age,
        },
        "margin_ns": margin,
        "accepted": bool(accepted),
        "read_stops_ns": reads,
        "age_from_first_stop_ns": decision - reads[0],
        "margin_from_first_stop_ns": reads[0] + TTL - decision,
        "max_reported_stamp_span_ns": max(spans),
        "observed_resets": 1,
        "audit_writes": 0,
        "audit_intervals_ns": audits,
        "final_since_kill_ns": total,
        "result": result,
    }
    runs = []
    for i, (tick, freq, scaled) in enumerate(normal, 1):
        if not runs or runs[-1]["net_scaled"] != scaled:
            runs.append(dict(first=i, last=i, tick_us=tick, freq_scaled=freq,
                             net_scaled=scaled, ppm=scaled / 65536))
        runs[-1]["last"] = i
    report.update(
        unit=unit, guest_clocksource=clocksource,
        active_samples=count_fast, active_mono_ns=mono, active_raw_min_ns=raw_min,
        active_raw_max_ns=raw_max, active_kernel_ppm=19970,
        active_lower_ppm=(mono - raw_max) * 1000000 / raw_max,
        active_upper_ppm=(mono - raw_min) * 1000000 / raw_min,
        residual_ppm_before_flags=0, stale_maxerror_us=errors, modes=0x1014, rate_writes=0,
        remaining_ns=remaining, receipt_age_ns=receipt,
        receipt_margin_ns=TTL - receipt if receipt else None,
        stock_samples=len(normal), stock_runs=runs,
        stock_max_ppm=max((x["ppm"] for x in runs), default=None),
        stock_over_2000=any(x["ppm"] > 2000 for x in runs) if normal else None,
        old_verified=False, utc=False, gpu=False,
    )
    return report


def logs():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--root", required=True, type=Path)
    root = parser.parse_args().root
    for unit in UNITS:
        folder = "labpass" if unit == 1217 else "labready"
        data = (root / folder / "logs" / f"units{unit}.log").read_bytes()
        report = verify(data, unit)
        require(report["log_sha256"] == UNITS[unit], "archived log changed")
        yield unit, data, report


if __name__ == "__main__":
    print(json.dumps([report for _, _, report in logs()], indent=2))
