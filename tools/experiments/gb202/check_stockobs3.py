"""Offline cross-check of STOCKOBS3 through the collector and NEURO coverage.

Pass the private synthetic fixture directory. Only the four pinned modules
are copied. The fixture mocks all probes and denies subprocess and network I/O.
"""

from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
from unittest.mock import patch


PINS = {
    "candidate/collect.py": "cfa8a2ffee06146665271040da2deaa7880ac24a83c9b45c18e080ba1603f372",
    "candidate/miner_gpu.py": "ac447a74515198600e9ae270bf7ee97ceabd2dcb1f572c5fbb87913dca191e0e",
    "test_copy.py": "9d7613078227eb49da4e14f97277df546d5452d31de24eb31cab2d64b2e1742a",
    "test_stockobs2.py": "da36f16dd3d36503d0a241c73bef789f71b04c21fb39a8ac9cfe951482b40f6d",
}
LIMIT = 1 << 20


def exercise(fixture):
    check = runpy.run_path(str(Path(__file__).with_name("stock_observation.py")))["collected_coverage"]
    case = fixture["Regressions"]()
    boot, stamp, observe = fixture["BOOT"], fixture["STAMP"], fixture["guest"]
    off = stamp + b"GPU2 disabled\n"

    def record():
        frame = ("@clock\nUTC\n" + boot + "\n@miner\n" + json.dumps(case.status)
                 + "\n@miner_gpu\n" + json.dumps(observe()) + "\n@xid\nOK\n")
        row = case.wire(frame)
        case.assertNotIn("miner_gpu_parse_error", row)
        return row

    def coverage(rows):
        # Keep the actual guest intervals. Give gaps a deliberately generous
        # budget, so a failed observation alone must break the series.
        start = rows[0]["miner_gpu"]["interval_ns"][0]
        end = rows[-1]["miner_gpu"]["interval_ns"][1]
        return check(rows, start, end, end - start, boot_id=boot)

    def rejected(row, reason):
        case.assertEqual(row["miner_gpu"], dict(source=reason, enabled_count=None, resident_count=None))
        case.log.write_bytes(case.head)
        following = record()
        case.assertEqual(coverage([first, following])["samples"], 2)
        with case.assertRaises(ValueError):
            coverage([first, row, following])

    try:
        case.setUp()
        first = record()
        for text, reason in (
            (stamp + b"GPU2 -> disabled\n", "ambiguous_transition"),
            (stamp + b"GPU2 => disabled\n", "ambiguous_transition"),
            (b"x" * (LIMIT - 1), "log_incomplete"),
            (b"x" * LIMIT, "log_at_limit"),
            (b"x" * LIMIT + b"\n", "log_over_limit"),
        ):
            case.log.write_bytes(case.head + text)
            rejected(record(), reason)

        # Append an event after the final data read, before its metadata check.
        pread = os.pread
        reads = 0

        def late(fd, size, offset):
            nonlocal reads
            data = pread(fd, size, offset)
            if offset == len(case.head):
                reads += 1
                if reads == 2:
                    with case.log.open("ab") as log:
                        log.write(off)
            return data

        case.after_cursor(b"sample")
        with patch.object(os, "pread", late):
            raced = record()
        case.assertEqual(reads, 2)
        stable = record()["miner_gpu"]
        case.assertEqual((stable["enabled_count"], stable["resident_count"]), (3, 4))
        rejected(raced, "log_changed")

        # A zero cursor has no preceding byte. Check both ends of a full tail.
        case.save(offset=0)
        filler = b"x" * (LIMIT - len(off) - 1) + b"\n"
        for payload in (off + filler, filler + off):
            case.log.write_bytes(payload)
            case.assertEqual(record()["miner_gpu"]["enabled_count"], 3)

        # Demonstrate the limit of the evidence. Rewrite the same inode before
        # either pass. A pre-cursor change is invisible with a stale seed mask.
        case.save()
        case.log.write_bytes(off + b"." * (len(case.head) - len(off) - 1) + b"\n")
        stale = record()
        case.assertEqual(stale["miner_gpu"]["enabled_count"], 4)
        case.assertEqual(coverage([first, stale])["samples"], 2)
        case.save(offset=0)
        case.assertEqual(record()["miner_gpu"]["enabled_count"], 3)
    finally:
        case.doCleanups()


def main(source):
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        (root / "candidate").mkdir()
        for name, digest in PINS.items():
            data = (source / name).read_bytes()
            if sha256(data).hexdigest() != digest:
                raise ValueError(f"fixture mismatch {name}")
            (root / name).write_bytes(data)
        with patch.object(sys, "argv", [__file__, str(root / "candidate")]):
            exercise(runpy.run_path(str(root / "test_stockobs2.py")))
    print("Six series with explicit failed observations rejected. Stable retry 3/4, two zero-cursor boundaries passed.")
    print("Known limit reproduced. Same inode with rewritten prefix gives 4 vs 3 on full read.")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: check_stockobs3.py STOCKOBS3_DIRECTORY")
    main(Path(sys.argv[1]))
