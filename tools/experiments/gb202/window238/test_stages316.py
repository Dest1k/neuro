# SPDX-License-Identifier: MIT
"""Reproduce the three independent timelines without contacting the site."""
from hashlib import sha256
import json
import os
from pathlib import Path
import unittest


DATA = json.loads(Path(__file__).with_name("stages316-relative.json").read_bytes())
CALLS = DATA["calls"]
ARCHIVE = os.environ.get("WINDOW238_STAGES316")


class Stages(unittest.TestCase):
    def timeline(self, clock, *keys):
        last = 0
        for row in CALLS:
            stamps = [row[clock][k] for k in keys]
            self.assertEqual(stamps, sorted(stamps))
            self.assertGreaterEqual(stamps[0], last)
            yield (stamps[0] - last, *stamps)
            last = stamps[-1]

    def test_sender_observations(self):
        self.assertEqual(DATA["sender_clock"], "monotonic ns")
        self.assertEqual([r["i"] for r in CALLS], [1, 2, 3, 4])
        self.assertEqual([r["input_bytes"] for r in CALLS], [12132] * 4)
        self.assertEqual([r["connection_group"] for r in CALLS], [1, 2, 3, 4])
        samples = self.timeline("sender", "call_begin", "enter", "prepared",
                                "back", "complete", "call_end")
        segments, shares = [], []
        for gap, start, first, ready, back, complete, end in samples:
            segments.append((gap, end-start, first-start, back-ready, back == complete))
            shares.append(round(100 * (back-ready) / (end-start), 6))
        self.assertEqual(segments, [
            (0, 2160523807, 334871810, 1764344175, False),
            (308406215, 2088769648, 348356359, 1679874271, True),
            (301234888, 2102093096, 337342119, 1705721064, True),
            (306037206, 2102789598, 319130953, 1724020329, True),
        ])
        self.assertEqual((min(shares), max(shares)), (80.424104, 81.987296))

    def test_control_invocation(self):
        self.assertEqual(DATA["control_clock"], "monotonic ns")
        times = self.timeline("control", "enter", "prepared", "call", "back",
                              "decoded", "emit")
        self.assertEqual([(gap, call-start, back-call, end-back)
                          for gap, start, _, call, back, _, end in times], [
            (0, 44277856, 1764027690, 191405),
            (674944566, 44541582, 1679594286, 145145),
            (656009783, 44257537, 1704458533, 144012),
            (640089868, 44391534, 1724015808, 141621),
        ])

    def test_guest_pair_boundaries(self):
        self.assertEqual(DATA["guest_clock"], "CLOCK_BOOTTIME ns")
        self.assertIs(DATA["boot_id_read"], False)
        self.assertEqual([r["pair"] for r in CALLS], [1, 1, 2, 2])
        times = list(self.timeline("guest", "begin_ns", "end_ns"))
        self.assertEqual([b-a for _, a, b in times], [2940, 3703, 3352, 3933])
        self.assertEqual([gap for gap, _, _ in times[1:]], [2408600194, 2407864330, 2408563905])
        within = [times[i][0] for i in range(1, len(CALLS))
                  if CALLS[i-1]["pair"] == CALLS[i]["pair"]]
        self.assertEqual(within, [2408600194, 2408563905])
        self.assertLess(max(within), 6_000_000_000)

    @unittest.skipUnless(ARCHIVE, "requires the local clock-only archive")
    def test_local_projection(self):
        raw = (Path(ARCHIVE) / "relative.json").read_bytes()
        self.assertEqual(sha256(raw).hexdigest(),
                         "914ccd3eb5ccf79ceb8cef39ad3e02200ce0abcfc23a8c0cb71c3eeca9d2b2df")
        src = json.loads(raw)
        for key in ("access_change", "grant", "hardware_trial", "boot_id_read", "reuse_observed"):
            self.assertIs(src[key], False)
        first = src["rows"][0]
        self.assertEqual(len({r["tag"] for r in src["rows"]}), 4)
        for r, published in zip(src["rows"], CALLS, strict=True):
            control = r["control"]
            self.assertEqual(r["transport"]["returncode"], 0)
            self.assertIs(control["terminal_ok"], True)
            self.assertIsNone(r["control_durations"]["acceptance_timestamp"])
            self.assertEqual(control["guest"]["tag"], r["tag"])
            self.assertEqual(control["first_matching_call"], published["connection_group"])
            self.assertEqual((r["pair"], r["i"], r["sizes"]["stdin"]),
                             (published["pair"], published["i"], published["input_bytes"]))
            sender = dict(r["sender_ns"], **r["transport"]["stdout_lines_ns"])
            for clock, source, origin in (
                ("sender", sender, first["sender_ns"]["call_begin"]),
                ("control", control, first["control"]["enter"]),
                ("guest", control["guest"], first["control"]["guest"]["begin_ns"]),
            ):
                for key, stamp in published[clock].items():
                    self.assertEqual(source[key] - origin, stamp)
