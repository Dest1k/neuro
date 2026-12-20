"""Read-only validator for the two guest rounds, CLI takes a single log path."""

import sys
from collections import Counter
from pathlib import Path


def verify(data: str) -> None:
    lines = data.splitlines()
    markers = [line for line in lines if line.startswith("ISOLATE2_")]
    names = (
        "systemd-timesyncd.service",
        "dbus-org.freedesktop.timesync1.service",
        "chrony.service",
        "chronyd.service",
    )
    alias = names[1]
    expected = [
        "ISOLATE2_UNITS manager=255.4-1ubuntu8.18",
        "ISOLATE2_BOOT guarded=4 owners=0 markers=0",
    ]
    for rid in (1, 2):
        expected.append(
            f"ISOLATE2_DBUS round={rid} result=Call failed: Unit {alias} is masked."
        )
        expected.append(
            f"ISOLATE2_PROPERTY round={rid} result=Failed to get property ServerName on interface org.freedesktop.timesync1.Manager: Unit {alias} is masked."
        )
        expected.extend(
            f"ISOLATE2_UNITS rejected round={rid} unit={unit} reason=masked"
            for unit in names
        )
    expected.extend(
        [
            "ISOLATE2_UNITS PASS rejections=8 dbus_masked=2 property_masked=2 utc=0 gpu=0",
            "ISOLATE2_END rc=0",
        ]
    )
    if markers != expected:
        raise ValueError("Incomplete, duplicated or unexpected guest records")
    pins = (
        (Path(__file__).parent / "rootfs/isolate2-pins.sha256").read_text().splitlines()
    )
    hosts = [line for line in lines if line.startswith("GUEST ")]
    if hosts not in [
        ["GUEST 6.8.0-155-generic tsc lo"],
        ["GUEST 6.8.0-155-generic tsc-early lo"],
    ]:
        raise ValueError("Unexpected kernel, clocksource or NICs")
    required = [item.split()[1] + ": OK" for item in pins] + [
        hosts[0],
        "Detected virtualization qemu.",
    ]
    counts = Counter(lines)
    if len(set(required)) != 20 or any(counts[item] != 1 for item in required):
        raise ValueError("Guest environment or file digests")
    for needle, count in [
        ("systemd 255.4-1ubuntu8.18 running in system mode", 1),
        (
            f"Activating via systemd: service name='org.freedesktop.timesync1' unit='{alias}'",
            4,
        ),
        (
            f"Activation via systemd failed for unit '{alias}': Unit {alias} is masked.",
            4,
        ),
        ("reboot: Power down", 1),
    ]:
        if data.count(needle) != count:
            raise ValueError(needle)


if __name__ == "__main__":
    (path,) = sys.argv[1:]
    verify(Path(path).read_text())
    print("PASS 18 pins, 8 systemctl rejections, 4 D-Bus rejections")
