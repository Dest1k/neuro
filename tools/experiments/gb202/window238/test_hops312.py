# SPDX-License-Identifier: MIT
"""Reproduce the two timelines independently. No calls to the test route."""
from hashlib import sha256
import json
import os
from pathlib import Path
import unittest


DATA = json.loads(Path(__file__).with_name("hops312-relative.json").read_bytes())
CALLS = DATA["calls"]
ARCHIVE = os.environ.get("WINDOW238_HOPS312")


class Hops(unittest.TestCase):
    def test_sender(self):
        self.assertEqual(DATA["sender_clock"], "monotonic")
        self.assertEqual([r["i"] for r in CALLS], [1, 2, 3, 4])
        self.assertEqual([r["input_bytes"] for r in CALLS], [40108, 12132, 12132, 40108])
        names = ("call_begin", "spawn_begin", "spawn_end", "stdin_end",
                 "stdout_first", "call_end")
        gaps, segments, shares = [], [], []
        end = 0
        for row in CALLS:
            times = [row["sender"][key] for key in names]
            self.assertEqual(times, sorted(times))
            self.assertEqual(row["output_bytes"], 157)
            start, _, _, written, answer, done = times
            gaps.append(start - end)
            segments.append((written - start, answer - written, done - answer, done - start))
            shares.append(round(100 * (answer - written) / (done - start), 2))
            end = done
        self.assertEqual(gaps, [0, 217359217, 212713399, 214315705])
        self.assertEqual(segments, [
            (3448013, 3252837425, 29861712, 3286147150),
            (2883810, 8767175948, 42740361, 8812800119),
            (3341212, 3250023114, 29622612, 3282986938),
            (3492813, 2263108405, 26904001, 2293505219),
        ])
        self.assertEqual((min(shares), max(shares)), (98.67, 99.48))

    def test_guest(self):
        self.assertEqual(DATA["guest_clock"], "boottime")
        self.assertIs(DATA["boot_id_checked"], False)
        marks = [r["guest"] for r in CALLS]
        durations = [m["end_ns"] - m["begin_ns"] for m in marks]
        gaps = [b["begin_ns"] - a["end_ns"] for a, b in zip(marks, marks[1:])]
        self.assertEqual(durations, [3238, 3400, 7984, 3875])
        self.assertEqual(gaps, [7911054957, 4613025130, 2511405681])
        self.assertEqual(gaps[0] - 6_000_000_000, 1_911_054_957)

    @unittest.skipUnless(ARCHIVE, "requires the local clock-only archive")
    def test_projection_from_recorded_events(self):
        raw = (Path(ARCHIVE) / "relative.json").read_bytes()
        self.assertEqual(sha256(raw).hexdigest(),
                         "4216cb2d9c7be9e4ece750cae7f64177d84c9bcd9553690ec6617a9e281dafde")
        source = json.loads(raw)
        for key in ("access_change", "grant", "hardware_trial", "boot_id_read"):
            self.assertIs(source[key], False)
        rows = source["rows"]
        origin = rows[0]["sender_ns"]["call_begin"]
        guest_origin = rows[0]["guest"]["begin_ns"]
        self.assertEqual(len(set(r["tag"] for r in rows)), 4)
        for row, published in zip(rows, CALLS, strict=True):
            self.assertEqual(row["transport"]["returncode"], 0)
            self.assertEqual(row["tag"], row["guest"]["tag"])
            tx = [v for v in row["pipe_events"] if v[0:2] == ["stdin", "write"] and v[4]]
            rx = [v for v in row["pipe_events"] if v[0:2] == ["stdout", "read"] and v[4]]
            self.assertEqual(sum(v[4] for v in tx), published["input_bytes"])
            self.assertEqual(sum(v[4] for v in rx), published["output_bytes"])
            host = dict(row["sender_ns"], stdin_end=tx[-1][3], stdout_first=rx[0][3])
            for key, value in published["sender"].items():
                self.assertEqual(value, host[key] - origin)
            for key, value in published["guest"].items():
                self.assertEqual(value, row["guest"][key] - guest_origin)
