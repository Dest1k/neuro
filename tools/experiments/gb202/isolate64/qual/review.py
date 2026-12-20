"""Offline transcript check for four isolated CLOCKQUAL3 cases. Does not grant admission."""

import re
import sys
from pathlib import Path


def require(condition, label):
    if not condition:
        raise ValueError(label)


def verify(text):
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
    rows = iter(
        line
        for line in text.splitlines()
        if line.startswith(
            (
                "GUEST ",
                "CASE ",
                "RUN ",
                "SYNC ",
                "LOSS ",
                "PROBE ",
                "PENDING ",
                "SEAL ",
                "FENCE ",
                "CLEAR ",
                "BLOCK ",
                "TRACE ",
                "OUTCOME ",
                "FINAL ",
                "QUAL3_END ",
            )
        )
    )

    def expect(pattern):
        line = next(rows, "")
        m = re.fullmatch(pattern, line)
        require(m, "expected " + pattern)
        return m.groups()

    def sample(name, flags=0x2040, late=False):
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
        require((span >= 500000) == late and ok == int(not late), name)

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
        return mono + boot

    expect(r"GUEST 6\.8\.0-155-generic \S+ lo")
    (case,) = expect("CASE (ack|late|uncertain|release)")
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
    if case == "release":
        expect(r"FENCE unexpected pid=\d+")
        expect(seal)
        expect("CLEAR unrelated_gone=1 spent_before_dispatch=0")
    expect("RUN badread" if case == "late" else "RUN restore")
    if case == "uncertain":
        expect(r"FENCE unexpected pid=\d+")
        expect(r"PROBE REFUSED line=\d+ errno=\d+ check=fence\(\)==1")
        expect("BLOCK unconfirmed_writer=1 spent=0 effects=0 utc=0 gpu=0")
    else:
        sample("FIRST", 0)
        sample("AFTER_EXIT", 0)
        delta("BASE_TO_EXIT")
        expect("PROBE QUARANTINE modes=0x6016")
        expect("TRACE claim_before_effect=1 exact_bytes=1 modes=0x6016 effects=1")
        observed_ns = 0
        if case == "ack":
            expect("TRACE lost_ack=1")
        else:
            sample("IMMEDIATE")
            sample("AFTER_RETURN", late=case == "late")
            post = delta("POST")
            four = delta("FOUR")
            require(10**9 <= post < four, "post order")
            observed_ns = four
            if case == "late":
                expect(r"PROBE REFUSED line=\d+ errno=\d+ check=strict_base\(d\) && .+")
            else:
                (age,) = expect(r"PROBE DECISION delta_ns=(\d+)")
                require(four <= int(age) < 1300000000, "expired")
                observed_ns = int(age)
                expect(
                    "PROBE RETURN_OK rate_write=1 exact=1 cancel=0 synced_claim=0 gpu=0"
                )
        rc = {"ack": 137, "late": 2, "release": 0}[case]
        (writer_ns,) = expect(rf"OUTCOME writer_rc={rc} elapsed_ns=([1-9]\d*)")
        # BOOTTIME around the entire child contains FIRST through the last
        # observation. It cannot date receipt relative to FIRST on its own.
        require(observed_ns < int(writer_ns), "writer order")
        expect("SYNC after b false")
        expect(seal)
        expect("RUN audit")
        sample("FINAL")
        audit_ns = delta("AUDIT")
        expect("PROBE AUDIT_OK write=0 exact=1 synced_claim=0 gpu=0")
        expect("SYNC later b false")
        (elapsed,) = expect(
            r"FINAL elapsed_after_kill_ns=(\d+) effects=1 audit_writes=0 cancel=0 old_verified=0 utc=0 gpu=0"
        )
        # From the same BOOTTIME origin, audit follows both the writer
        # and the supervisor's 10 s wait, even though RestartSec is only 8 s.
        require(
            int(elapsed) > max(10_000_000_000, int(writer_ns)) + audit_ns, "audit order"
        )
    expect("QUAL3_END rc=0")
    require(next(rows, None) is None, "extra records")
    return case


if __name__ == "__main__":
    for name in sys.argv[1:]:
        print(
            verify(Path(name).read_text()),
            "expected isolated outcome only, UTC=0 GPU=0",
        )
