"""Read one complete ISOLATE2 TCG recover log. Never authorizes UTC or hardware."""

import re
import sys
from pathlib import Path

NS = 1_000_000_000
MS = 1_000_000
SCALE = 65536
TIMESTAMP = r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z "


def require(ok, label):
    if not ok:
        raise ValueError(label)


def verify(text):
    rows = iter(text.splitlines())

    def expect(pattern):
        match = re.fullmatch(pattern, next(rows, ""))
        if match is None:
            raise ValueError(f"expected {pattern}")
        return tuple(map(int, match.groups()))

    def sample(name, allowed=(0,), flags=0x2040):
        stale = flags == 0
        tick, scaled, error, span, safe = expect(
            f"PROBE {name} "
            r"tick=([0-9]+) freq_scaled=0 net_scaled=(-?[0-9]+) "
            f"state={0 if stale else 5} flags={flags:#x} phase=0 queue_us=0 "
            r"maxerror_us=([0-9]+) stamp_span_ns=([0-9]+) safe=([01])"
        )
        ppm = (tick - 10000) * 100
        require(ppm in allowed and scaled == ppm * SCALE, "rate")
        require(span < 500_000, f"{name} stamp_span_ns={span} >= 500000")
        require(safe == 1, f"{name} unsafe read")
        require(0 < error < 16_000_000 if stale else error == 16_000_000, "maxerror")
        return ppm

    def interval(name):
        mono, wall_diff, boot_diff, raw_diff = expect(
            f"PROBE {name} "
            r"mono_ns=([0-9]+) wall_minus_mono_ns=(-?[0-9]+) "
            r"boot_minus_mono_ns=(-?[0-9]+) mono_minus_raw_ns=(-?[0-9]+)"
        )
        boot = mono + boot_diff
        raw = mono - raw_diff
        require(mono > 0 and mono + wall_diff > 0 and abs(wall_diff) < 3 * MS, "wall")
        require(boot > 0 and abs(boot_diff) < MS, "suspend")
        require(0 < raw < 3600 * NS, "raw")
        require(
            abs(raw_diff) * 1_000_000 <= raw * 2101 + MS * 1_000_000,
            "raw discontinuity",
        )
        return mono, boot

    expect(r"GUEST 6\.8\.0-155-generic tsc lo")
    sample("OBSERVE", flags=0x40)
    sample("BASE")
    expect("PROBE BASELINE_OK")
    expect(TIMESTAMP + r"chronyd version 4\.5 starting \([+A-Z0-9 -]+\)")
    expect(TIMESTAMP + "Selected source FAKE")
    # Keep the direction from the observed tick, not the claimed exit rate.
    ppm = sample("OBSERVE", (-2000, 2000), flags=0)
    count, sig = expect(r"SUP_SLEW samples=([0-9]+) signal=(9|15)")
    require(count > 0, "source")
    if sig == 15:
        expect(TIMESTAMP + "chronyd exiting")
    residual = ppm if sig == 9 else 0
    expect(f"SUP_EXIT residual_scaled={residual * SCALE}")
    sample("AFTER_EXIT", (residual,), flags=0)
    interval("BASE_TO_EXIT")
    expect("PROBE QUARANTINE modes=" + ("0x6016" if residual else "0x2014"))
    sample("IMMEDIATE")
    sample("AFTER_RETURN")
    mono, boot = interval("POST")
    expect(
        f"PROBE RETURN_OK rate_write={int(bool(residual))} exact=1 cancel=0 synced_claim=0 gpu=0"
    )
    expect(
        r"PROBE REFUSED line=[1-9][0-9]* errno=0 check=lstat\(SPENT,&st\)<0 && errno==ENOENT"
    )
    sample("FINAL")
    (elapsed,) = expect(
        r"SUP_END return_ns=([0-9]+) no_cancel=1 second_refused=1 no_sync_claim=1 gpu=0"
    )
    # The supervisor measured BOOTTIME through the first restore only.
    require(1050 * MS <= mono < elapsed < 1300 * MS and boot < elapsed, "ttl")
    expect("ISOLATE2_END rc=0")
    expect(r"\[ *[0-9]+\.[0-9]+\] reboot: Power down")
    require(next(rows, None) is None, "extra record")
    return sig, residual


if __name__ == "__main__":
    (path,) = sys.argv[1:]
    print("GUEST ONLY, UTC=0 GPU=0", verify(Path(path).read_text()))
