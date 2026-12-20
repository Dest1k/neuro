"""Read-only evidence check for the two CLOCKBOUND5 outcomes, not a live gate."""

import hashlib
import json
import re
import sys
from pathlib import Path

TTL = 1_300_000_000


def require(ok, why):
    if not ok:
        raise ValueError(why)


def verify(data):
    text = data.decode().replace("\r", "")
    for marker in (
        "systemd 255.4-1ubuntu8.18 running in system mode",
        "Selected source FAKE",
        "chronyd version 4.5 starting",
        "reboot: Power down",
    ):
        require(text.count(marker) == 1, marker)
    require(
        not any(
            x in text for x in ("FAIL ", "Could not", "panic", "CONTROLLER refused")
        ),
        "guest error",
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
        "RECONCILE",
        "UNCERTAIN",
    )
    rows = iter(r for r in text.splitlines() if r.partition(" ")[0] in prefixes)

    def expect(pattern):
        found = re.fullmatch(pattern, next(rows, ""))
        require(found, "expected " + pattern)
        return found.groups()

    def nums(pattern):
        return tuple(map(int, expect(pattern)))

    # Retain CLOCKQUAL3 sample and clock checks, without the bad-read exception.
    def sample(name, flags=0x2040):
        tick = 10000 if flags else 10020
        state = 5 if flags else 0
        scaled = (tick - 10000) * 6553600
        error, span, ok = map(
            int,
            expect(
                rf"PROBE {name} tick={tick} freq_scaled=0 net_scaled={scaled} state={state} flags={flags:#x} "
                r"phase=0 queue_us=0 maxerror_us=(\d+) stamp_span_ns=(\d+) safe=([01])"
            ),
        )
        require((error == 16000000 if flags else 0 < error < 16000000), name)
        require(span < 500000 and ok == 1, name)

    def delta(name):
        mono, wall, boot, raw = map(
            int,
            expect(
                rf"PROBE {name} mono_ns=(\d+) wall_minus_mono_ns=(-?\d+) boot_minus_mono_ns=(-?\d+) mono_minus_raw_ns=(-?\d+)"
            ),
        )
        require(0 < mono and abs(wall) < 3000000 and abs(boot) < 1000000, name)
        require(mono + wall > 0 and mono + boot > 0, name)
        require(0 < mono - raw < 3600 * 10**9, name)
        require(abs(raw) * 1000000 <= (mono - raw) * 2101 + 10**12, name)
        if name != "BASE_TO_EXIT":
            require(max(mono, mono + boot) < 1300000000, name)
        if name == "POST":
            require(mono >= 10**9, "post monotonic")
        return mono + boot, mono + wall

    expect(r"GUEST 6\.8\.0-155-generic \S+ lo")
    (case,) = expect("CASE (fresh|stall)")
    stall = case == "stall"
    expect("SYNC baseline b false")
    expect("RUN observe")
    sample("OBSERVE", 0x40)
    expect("RUN baseline")
    sample("VIRGIN", 0x40)
    sample("BASE")
    expect("PROBE BASELINE_OK")
    expect("LOSS controller=gone")
    expect("PENDING clock=auto-restart")
    expect("SEAL guest_start_refused=2")
    seal = "SEAL masked=6 jobs=0 main=0 restarts=0"
    expect(seal)
    expect("SYNC orphan b true")
    expect("RUN stall" if stall else "RUN restore")
    if stall:
        sample("FIRST", 0)
        sample("AFTER_EXIT", 0)
        delta("BASE_TO_EXIT")
        expect("PROBE QUARANTINE modes=0x6016")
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
    reaped, end, full = nums(
        r"OUTCOME writer_rc=137 reaped=(\d+) end=(\d+) full_ns=(\d+) blocked=1 expired=1"
    )
    cutoff, read_done = nums(
        r"GUARD cutoff=(\d+) read_done=(\d+) spent=1 exact_args=1 syscall_exit=1"
    )
    decision, age, margin = nums(
        r"EXTERNAL decision=(\d+) age_ns=(\d+) margin_ns=(-?\d+) accepted=0 effects_seen=1"
    )
    require(channel > 0 and pid > 1 and frames == 1 + int(stall), "attempt")
    require(0 < begin < first <= received <= entry < effect < deadline, "dispatch")
    require(received < begin + TTL and first + TTL == deadline, "absolute deadline")
    require(
        deadline <= cutoff <= reaped <= end <= read_done <= decision, "timeout order"
    )
    require(
        full == end - begin
        and age == decision - first
        and margin == deadline - decision <= 0,
        "ages",
    )
    if stall:
        require(
            link[:5] == (pid, channel, first, fourth, inner),
            "different child or samples",
        )
        require(
            effect < fourth - post < fourth <= inner <= delivered < deadline, "delivery"
        )
        require(fourth - first == four and inner - first == inside, "inner origin")
    else:
        require((fourth, inner, delivered) == (0, 0, 0), "unconfirmed frame")

    def audit():
        expect("RUN audit")
        sample("FINAL")
        elapsed, _ = delta("AUDIT")
        expect("PROBE AUDIT_OK write=0 exact=1 synced_claim=0 gpu=0")
        return elapsed

    immediate = audit()
    expect("RECONCILE separate=1 retry=0 accepted=0")
    expect("SYNC after b false")
    expect(seal)
    later = audit()
    expect("SYNC later b false")
    (total,) = nums(
        r"FINAL elapsed_after_kill_ns=(\d+) effects_seen=1 audit_writes=0 cancel=0 old_verified=0 utc=0 gpu=0"
    )
    require(total > max(10**10, decision - begin + immediate) + later, "audit order")
    expect("BOUND5_END rc=0" if stall else "BOUND5_END rc=2")
    require(next(rows, None) is None, "extra records")
    return {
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
            "fourth": fourth - first if stall else None,
            "inner": inner - first if stall else None,
            "delivered": delivered - first if stall else None,
            "cutoff": cutoff - first,
            "reaped": reaped - first,
            "read_done": read_done - first,
            "decision": age,
        },
        "margin_ns": margin,
        "accepted": False,
        "observed_resets": 1,
        "audit_writes": 0,
        "audit_intervals_ns": [immediate, later],
        "final_since_kill_ns": total,
        "result": "post_check_timeout" if stall else "incomplete_before_deadline",
    }


if __name__ == "__main__":
    pair = [verify(Path(p).read_bytes()) for p in sys.argv[1:]]
    require(
        [p["case"] for p in pair] == ["fresh", "stall"], "expected the distinct pair"
    )
    print(json.dumps(pair, indent=2))
