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


def verify(data, *, long_offset=False, reserve=False, auth2=None):
    require(auth2 in (None, "fast", "zero") and not (reserve and auth2), "profile")
    long_offset = long_offset or bool(auth2)
    require(not reserve or long_offset, "--reserve requires --long-offset")
    residual_tick = 10019 if reserve else 10020
    if auth2:
        zero = auth2 == "zero"
        residual_tick = 10200 if zero else 10198
        slew = 19970 if zero else 19790
        lo_ppm, hi_ppm = (19969, 19971) if zero else (19788, 19792)
        lo_freq, hi_freq = (-30, -30) if zero else (-12, -8)
        base_scaled = (residual_tick - 10000) * 6553600
    text = re.sub(r"\r{1,2}\n", "\n", data.decode())
    require("\r" not in text and "\0" not in text, "unexpected control byte")
    require("FAIL " not in text, "guest error")
    position = -1
    for marker in (
        "GUEST ",
        "systemd 255.4-1ubuntu8.18 running in system mode",
        "Detected virtualization qemu.",
        "Detected architecture x86-64.",
        "PROBE BASELINE_OK",
        "chronyd version 4.5 starting",
        "Selected source FAKE",
        "LOSS controller=gone",
        "BOUND5_END ",
        "reboot: Power down",
    ):
        require(text.count(marker) == 1 and text.index(marker) > position, marker)
        position = text.index(marker)
    require(
        not any(
            x in text for x in ("Could not", "panic", "CONTROLLER refused", "INVALID ")
        ),
        "guest error",
    )
    warning = "System clock wrong by "
    require(text.count(warning) == int(long_offset), "offset profile")
    if long_offset:
        match = re.search(
            r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ System clock wrong by "
            r"(\d+)\.(\d{6}) seconds$",
            text,
            flags=re.ASCII | re.MULTILINE,
        )
        require(match, "expected positive offset")
        offset_us = int(match[1]) * 1_000_000 + int(match[2])
        # Match the 24 s fixture to the nearest millisecond. Offline only.
        offset_match = abs(offset_us - 24_000_000) < 500
        if not auth2:
            require(offset_match, "offset not 24 s")
        require(
            text.index("Selected source FAKE") < match.start()
            < text.find(f"RATE rc=5 tick={residual_tick}") < text.index("LOSS controller=gone"),
            "offset order",
        )
    prefixes = (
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
        "SLOPE",
        "STOP",
        "CLEAN",
        "BRANCH",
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

    # Keep CLOCKQUAL3 sample and clock checks, using the virgin microsecond mode.
    def residual_freq(value):
        if auth2:
            require(lo_freq * 65536 <= value <= hi_freq * 65536, "AUTH2 frequency")
            return
        require(abs(value) <= (131072 if reserve else 0), "residual frequency")

    def sample(name, *, residual=False, clean_exit=False):
        tick = residual_tick if residual else 10000
        flags = 0 if residual and not long_offset else 0x40
        state = 5 if flags else 0
        freq, scaled, error, span, ok = nums(
            rf"PROBE {name} tick={tick} freq_scaled=(-?\d+) net_scaled=(-?\d+) state={state} flags={flags:#x} "
            r"phase=0 queue_us=0 maxerror_us=(\d+) stamp_span_ns=(\d+) safe=([01])"
        )
        if residual:
            residual_freq(freq)
        elif clean_exit:
            require(abs(freq) <= (0 if zero else 100 * 65536), "clean base")
        else:
            require(freq == 0, name)
        require(scaled == (tick - 10000) * 6553600 + freq, "net frequency")
        require((error == 16000000 if flags else 0 < error < 16000000), name)
        require(span < 500000 and ok == 1, name)
        spans.append(span)
        return freq

    def delta(name):
        mono, wall, boot, raw = nums(
            rf"PROBE {name} mono_ns=(\d+) wall_minus_mono_ns=(-?\d+) boot_minus_mono_ns=(-?\d+) mono_minus_raw_ns=(-?\d+)"
        )
        require(0 < mono and abs(wall) < 3000000 and abs(boot) < 1000000, name)
        require(mono + wall > 0 and mono + boot > 0, name)
        require(0 < mono - raw < 3600 * 10**9, name)
        if auth2:
            require(-(mono - raw) * 100 - 10**12 <= raw * 1000000
                    <= (mono - raw) * 20000 + 10**12, name)
            if name in ("POST", "AUDIT"):
                require(abs(raw) < 1000000, name)
        else:
            require(abs(raw) * 1000000 <= (mono - raw) * 2101 + 10**12, name)
        if name != "BASE_TO_EXIT":
            require(max(mono, mono + boot) < TTL, name)
        if name == "POST":
            require(mono >= 10**9, "post monotonic")
        return mono + boot, mono + wall

    (clocksource,) = expect(r"GUEST 6\.8\.0-155-generic (tsc|tsc-early) lo")
    clean = loss = 0
    if auth2:
        clean, loss = nums("BRANCH clean=([01]) loss=([01])")
    (case,) = expect("CASE (fresh|stall)")
    stall = case == "stall"
    require(clean + loss + stall <= 1, "overlapping branches")
    expect("SYNC baseline b false")
    expect("RUN observe")
    sample("OBSERVE")
    expect("RUN baseline")
    sample("VIRGIN")
    sample("BASE")
    expect("PROBE BASELINE_OK")
    while pending("RATE rc=5 tick=10000 "):
        expect("RATE rc=5 tick=10000 freq=0 status=0x40 err=16000000")
    transitions = []
    while pending("RATE "):
        if long_offset:
            (rate,) = nums(
                rf"RATE rc=5 tick={residual_tick} freq=(-?\d+) status=0x40 err=16000000"
            )
            ceiling = 20000 if auth2 else 2000
            require((residual_tick - 10000) * 6553600 + rate <= ceiling * 65536,
                    f"observed rate above +{ceiling} ppm")
            residual_freq(rate)
        else:
            (error,) = nums(r"RATE rc=0 tick=10020 freq=0 status=0x0 err=(\d+)")
            require(0 < error < 16_000_000, "rate maxerror")
            rate = 0
        transitions.append(rate)
    require(transitions, "missing residual rate")

    def slope(label, duration):
        n, low, high, mono, rmin, rmax, wall, boot = nums(
            rf"SLOPE {label} n=(\d+) low=(\d+) high=(\d+) mono=(\d+) "
            r"raw_min=(\d+) raw_max=(\d+) wall=(\d+) boot=(\d+)"
        )
        require(n > 0 and low <= high, "sample count or extrema")
        for bound in (low, high):
            residual_freq(bound - base_scaled)
        require(duration <= rmin <= rmax and rmax - rmin < 1000000, "RAW range")
        require(rmin < duration + 151000000 and rmin < n * 151000000, "RAW steps")
        require(abs(wall - mono) < 3000000 and abs(boot - mono) < 1000000, "slope clocks")
        require(rmin * (1000000 + lo_ppm) <= mono * 1000000
                <= rmax * (1000000 + hi_ppm), "slope ppm")
        # Conservative endpoint interval, rounded outwards to 10^-6 ppm.
        lower = (mono - rmax) * 10**12 // rmax
        upper = -((rmin - mono) * 10**12 // rmin)
        require(0 < lower <= upper <= 20000 * 10**6, "AUTH2 slope envelope")
        return dict(n=n, raw_min_ns=rmin, raw_max_ns=rmax, mono_ns=mono,
                    wall_ns=wall, boot_ns=boot, ppm_interval=[lower / 1e6, upper / 1e6],
                    tick_us=residual_tick, freq_scaled=[low-base_scaled, high-base_scaled],
                    net_scaled=[low, high], net_ppm=[low/65536, high/65536])

    if auth2:
        # A stall can be reported as a rejection even if its measured offset
        # missed the 24 s fixture. The caller pins the exact log and offset.
        require(offset_match or (stall and 0 < offset_us <= 30_000_000),
                "unexpected offset fixture")
        slopes = {"active": slope("active", 2_000_000_000)}
        uptime, = re.findall(r"^\[ *(\d+\.\d{6})\] reboot: Power down$", text, flags=re.MULTILINE)
        shutdown_us = int(uptime.replace(".", ""))
        require(shutdown_us > 0, "powerdown")
        metadata = dict(profile=auth2, maxslewrate_ppm=slew, maxdrift_ppm=0 if zero else 100,
                        offset_matches_24s_fixture=offset_match, shutdown_stamp_us=shutdown_us,
                        slopes=slopes, exact_target_tick_us=10000, exact_target_freq_scaled=0,
                        initial_state=5, initial_flags="0x40", initial_maxerror_us=16000000,
                        baseline_phase=0, baseline_queue_us=0, masked=6, gpu=False, utc=False)
    expect("LOSS controller=gone")
    if loss:
        slopes["no_source"] = slope("no_source", 3_000_000_000)
    if clean:
        require(text.count("chronyd exiting") == 1, "missing clean exit")
        expect("STOP qclock=success")
    else:
        expect("PENDING clock=auto-restart")
    expect("SEAL guest_start_refused=2")
    seal = "SEAL masked=6 jobs=0 main=0 restarts=0"
    expect(seal)
    expect("SYNC orphan b false" if long_offset else "SYNC orphan b true")
    if clean:
        samples = []
        for _ in range(2):
            expect("RUN observe")
            samples.append(sample("OBSERVE", clean_exit=True))
        require(samples[0] == samples[1], "unstable clean frequency")
        expect(seal)
        expect("SYNC later b false")
        expect("CLEAN observation_only=1 writes=0 utc=0 gpu=0")
        expect("BOUND5_END rc=0")
        require(not rows, "extra clean records")
        exact = samples == [0, 0]
        return dict(**metadata, case="clean", guest_clocksource=clocksource,
                    log_sha256=hashlib.sha256(data).hexdigest(), offset_us=offset_us,
                    rate_freq_scaled=transitions, residual_tick_us=10000,
                    residual_freq_scaled=samples[0], residual_ppm=samples[0]/65536,
                    returned_exact=exact, accepted=exact, observed_resets=0, restore_mask=None,
                    audit_writes=0, max_reported_stamp_span_ns=max(spans),
                    margin_from_first_stop_ns=None, age_from_first_stop_ns=None,
                    result="clean_exact" if exact else "clean_residual_rejected")
    expect("RUN stall" if stall else "RUN restore")
    has_probes = pending("PROBE FIRST ")
    require(has_probes or not stall, "stall without verified delivery")
    if has_probes:
        freq = sample("FIRST", residual=True)
        require(sample("AFTER_EXIT", residual=True) == freq, "unstable residual frequency")
        delta("BASE_TO_EXIT")
        expect("PROBE QUARANTINE modes=0x5016")
        sample("IMMEDIATE")
        sample("AFTER_RETURN")
        post, post_wall = delta("POST")
        four, _ = delta("FOUR")
        (inside,) = nums(r"PROBE DECISION delta_ns=(\d+)")
        require(10**9 <= post < four <= inside < TTL, "inner sequence")
        expect("PROBE RETURN_OK rate_write=1 exact=1 cancel=0 synced_claim=0 gpu=0")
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
    # trace.inc requires exactly nine intercepted reads before the sole write.
    # Early prefixes without a verified effect cannot qualify as an outcome.
    require(9 <= len(reads) <= 15, "missing pre-write reads")
    require(all(a < b for a, b in zip(reads, reads[1:])), "read order")
    require(channel > 0 and pid > 1 and frames == 1 + int(has_probes), "attempt")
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
    if has_probes:
        require(len(reads) == 15, "incomplete probes")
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
    else:
        require(stopped and (fourth, inner, delivered) == (0, 0, 0), "unconfirmed frame")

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
    expect("BOUND5_END rc=0" if accepted or stall else "BOUND5_END rc=2")
    require(not rows, "extra records")
    if accepted:
        result = "fresh"
    elif stall:
        result = "post_check_timeout"
    elif has_probes:
        result = "expired_external_decision"
    else:
        result = "incomplete_before_deadline"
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
            "fourth": fourth - first if has_probes else None,
            "inner": inner - first if has_probes else None,
            "delivered": delivered - first if has_probes else None,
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
    if long_offset:
        report.update(
            offset_us=offset_us,
            guest_clocksource=clocksource,
            orphan_ntp_synchronized=False,
            reserve_profile=reserve,
            residual_tick_us=residual_tick,
            rate_freq_scaled=transitions,
            residual_freq_scaled=freq if has_probes else None,
        )
    if auth2:
        require(has_probes and len(reads) == 15, "missing complete trace")
        require(offset_match or not accepted, "offset profile cannot qualify")
        require(bool(accepted) == (decision - reads[0] < TTL and not stopped),
                "first READS deadline")
        require((stall and stopped and decision - reads[0] >= TTL) or
                (not stall and not stopped and accepted), "AUTH2 outcome")
        report.update(metadata, case="loss" if loss else case,
                      restore_mask="0x5016", returned_exact=True,
                      residual_ppm=(base_scaled + freq) / 65536,
                      first_read_deadline_ns=reads[0] + TTL)
        if loss:
            report["result"] = "fresh_after_loss"
        del report["reserve_profile"]
    return report


def pair(logs, *, long_offset=False, reserve=False):
    reports = [verify(log, long_offset=long_offset, reserve=reserve) for log in logs]
    require([r["case"] for r in reports] == ["fresh", "stall"], "expected distinct pair")
    return reports


def arguments(*, tests=False):
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--long-offset", action="store_true")
    parser.add_argument("--reserve", action="store_true")
    parser.add_argument("--single", action="store_true")
    if tests:
        parser.add_argument("--reject-log", action="append", type=Path, default=[])
    parser.add_argument("logs", nargs="+", type=Path)
    args = parser.parse_args()
    if args.reserve and not args.long_offset:
        parser.error("--reserve requires --long-offset")
    if len(args.logs) != (1 if args.single else 2):
        parser.error("supply the fresh/stall pair, or --single and one log")
    return args


if __name__ == "__main__":
    args = arguments()
    logs = [p.read_bytes() for p in args.logs]
    profile = dict(long_offset=args.long_offset, reserve=args.reserve)
    results = [verify(logs[0], **profile)] if args.single else pair(logs, **profile)
    print(json.dumps(results, indent=2))
