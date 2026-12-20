"""Negative controls. Order of arguments is ack, late, uncertain, release."""

import re
import sys
from pathlib import Path

from review import verify


def test_logs(records):
    cases = ("ack", "late", "uncertain", "release")
    if tuple(map(verify, records)) != cases:
        raise ValueError(cases)
    checks = 0
    for i, record in enumerate(records):
        tests = [
            ("SYNC orphan b true", "SYNC orphan b false"),
            ("PENDING clock=auto-restart", ""),
            ("jobs=0", "jobs=1"),
            ("QUAL3_END rc=0", "QUAL3_END rc=2"),
            ("RUN baseline", "RUN baseline\nRUN baseline"),
        ]
        if i != 2:
            tests.extend(
                [
                    ("SYNC after b false", "SYNC after b true"),
                    ("claim_before_effect=1", "claim_before_effect=0"),
                    ("effects=1", "effects=2"),
                    ("audit_writes=0", "audit_writes=1"),
                    ("cancel=0", "cancel=1"),
                    ("RUN audit", "RUN restore\nRUN audit"),
                    ("0x6016", "0x4016"),
                    (r"elapsed_after_kill_ns=\d+", "elapsed_after_kill_ns=7999999999"),
                ]
            )
        if i == 0:
            end = re.search(r"FINAL elapsed_after_kill_ns=([0-9]+)", record)
            if not end:
                raise ValueError("ack duration")
            tests.extend(
                [
                    ("writer_rc=137", "writer_rc=0"),
                    ("TRACE lost_ack=1", "TRACE lost_ack=1\nPROBE RETURN_OK"),
                    ("old_verified=0", "old_verified=1"),
                    (r"elapsed_after_kill_ns=\d+", "elapsed_after_kill_ns=9000000000"),
                    (
                        r"writer_rc=137 elapsed_ns=\d+",
                        "writer_rc=137 elapsed_ns=" + end[1],
                    ),
                    (r"elapsed_after_kill_ns=\d+", "elapsed_after_kill_ns=10001000000"),
                    (
                        r"PROBE AUDIT mono_ns=.*",
                        "PROBE AUDIT mono_ns=800 wall_minus_mono_ns=0 boot_minus_mono_ns=-800 mono_minus_raw_ns=0",
                    ),
                ]
            )
        if i in (1, 3):
            tests.extend(
                [
                    (r" elapsed_ns=\d+", " elapsed_ns=1"),
                    (
                        r"PROBE POST mono_ns=.*",
                        "PROBE POST mono_ns=1299999999 wall_minus_mono_ns=0 boot_minus_mono_ns=0 mono_minus_raw_ns=0",
                    ),
                    (
                        r"PROBE POST mono_ns=.*",
                        "PROBE POST mono_ns=999999999 wall_minus_mono_ns=0 boot_minus_mono_ns=1 mono_minus_raw_ns=0",
                    ),
                ]
            )
        tests.append(
            [
                ("TRACE lost_ack=1", ""),
                (r"stamp_span_ns=\d+ safe=0", "stamp_span_ns=499999 safe=0"),
                ("spent=0", "spent=1"),
                (r"delta_ns=\d+", "delta_ns=1300000000"),
            ][i]
        )
        for old, new in tests:
            changed = re.sub(old, new, record, count=1)
            if changed == record:
                raise ValueError(old)
            try:
                verify(changed)
            except ValueError:
                checks += 1
            else:
                raise ValueError(old)
    return checks


if __name__ == "__main__":
    print(
        "Rejected", test_logs([Path(p).read_text() for p in sys.argv[1:]]), "mutations"
    )
