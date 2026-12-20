"""Run with the saved transcript from the positive SIGKILL case."""

import re
import sys
from pathlib import Path

from verify_clock import verify


def check(text):
    if verify(text) != (9, 2000):
        raise ValueError("use positive SIGKILL")
    changes = [
        ("flags=0x2040", "flags=0x0"),
        ("maxerror_us=16000000", "maxerror_us=15999999"),
        ("queue_us=0", "queue_us=1"),
        ("phase=0", "phase=1"),
        ("modes=0x6016", "modes=0x4002"),
        ("PROBE FINAL", "PROBE OBSERVE"),
        ("PROBE IMMEDIATE", "PROBE AFTER_RETURN"),
        ("SUP_EXIT", "SUP_EXIT residual_scaled=0"),
        ("no_cancel=1", "no_cancel=0"),
        ("second_refused=1", "second_refused=0"),
        (r"return_ns=[0-9]+", "return_ns=1300000000"),
        ("ISOLATE2_END rc=0", "ISOLATE2_END rc=2"),
        ("synced_claim=0", "synced_claim=1"),
        ("gpu=0", "gpu=1"),
        ("safe=1", "safe=0"),
        ("stamp_span_ns=[0-9]+", "stamp_span_ns=500000"),
        ("generic tsc lo", "generic dummy lo"),
        ("flags=0x40 ", "flags=0x2040 "),
        ("BASE_TO_EXIT mono_ns=[0-9]+", "BASE_TO_EXIT mono_ns=0"),
        ("mono_minus_raw_ns=-?[0-9]+", "mono_minus_raw_ns=900000000"),
        ("POST mono_ns=[0-9]+", "POST mono_ns=1049999999"),
        ("errno==ENOENT", "errno==ENOENT invalid=1"),
        ("SUP_END ", "SUP_END gpu=1 "),
        (r"(.*Selected source FAKE)\n(PROBE OBSERVE .*)", r"\2\n\1"),
        (r"PROBE FINAL .*", "PROBE FINAL"),
    ]
    # Keep MONOTONIC plausible while making the nested BOOTTIME interval
    # exceed the duration measured by the supervisor.
    post = re.search(r"PROBE POST mono_ns=([0-9]+)", text)
    if post is None:
        raise ValueError("missing POST")
    contradictory = re.sub(r"return_ns=[0-9]+", f"return_ns={int(post[1]) + 1}", text)
    contradictory = re.sub(
        r"(PROBE POST .* boot_minus_mono_ns=)-?[0-9]+", r"\g<1>100", contradictory
    )
    cases = [
        (before, re.sub(before, after, text, count=1)) for before, after in changes
    ]
    cases.append(("nested BOOTTIME", contradictory))
    for label, changed in cases:
        if changed == text:
            raise ValueError(f"mutation missed: {label}")
        try:
            verify(changed)
        except ValueError:
            continue
        raise ValueError(label)
    print("Rejected", len(cases), "mutations")


if __name__ == "__main__":
    (path,) = sys.argv[1:]
    check(Path(path).read_text())
