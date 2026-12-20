"""Negative controls on saved captures. No emulator, server or clock access."""

import re
import sys
from pathlib import Path

from review import review


def reject(data, test):
    try:
        review(data)
    except ValueError:
        return
    raise RuntimeError(f"false success: {test}")


def check(original, incomplete):
    review(original)
    reject(incomplete, "unconfirmed return")
    reject(original + original, "two boots")
    reject(original.split(b"CLOCKAPI4_END")[0], "no exit")
    early = (
        b"BOOT ",
        b"RETRY ",
        b"Retrying ",
        b"RETURN ",
        b"DENY ",
        b"AUDIT ",
        b"[",
    )
    rows = original[original.index(b"BUS before") :].splitlines()
    for marker in early:
        (row,) = [line for line in rows if line.startswith(marker)]
        reject(original.replace(b"BUS before", row + b"\nBUS before", 1), marker)
    first, second = re.findall(rb" request=([a-f0-9]{32})", original)
    substitutions = (
        (b"owner=0", b"owner=1"),
        (b"masked=1", b"masked=0"),
        (b"job=0", b"job=1"),
        (b"last_start=0", b"last_start=1"),
        (b"BUS after", b"BUS settled"),
        (b"BUS before", b"timesync1\nBUS before"),
        (second, first),
        (b"bytes 3745", b"bytes 3744"),
        (b"sha256 3e9", b"sha256 4e9"),
        (b"confirmed=yes mode=hot", b"confirmed=no"),
        (b"retry_ms " + re.search(rb"retry_ms (\d+)", original)[1], b"retry_ms 950"),
        (b"pending=0", b"pending=1"),
        (b"idle_ms " + re.search(rb"idle_ms (\d+)", original)[1], b"idle_ms 9999"),
        (b"release,release", b"release,admit"),
        (b"generations=2", b"generations=3"),
        (b"clean_stop=1", b"clean_stop=0"),
        (b"forbidden=0", b"forbidden=1"),
        (b"rc=0", b"rc=1"),
    )
    for before, after in substitutions:
        changed = original.replace(before, after, 1)
        if changed == original:
            raise RuntimeError("unapplied mutation")
        reject(changed, before)
    print(f"accepted=1 rejected={3 + len(early) + len(substitutions)}")


if __name__ == "__main__":
    check(Path(sys.argv[1]).read_bytes(), Path(sys.argv[2]).read_bytes())
