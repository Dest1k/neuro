"""Reproduce the two fixed diagnostic pairs from anonymized aggregates."""

import csv
import re
import unittest
from pathlib import Path

from tools.clock_edge33 import MARKS, required_savings, split_ticks

ROOT = Path(__file__).resolve().parents[1]


def pair(name):
    with (ROOT / "docs" / f"gb202-clock{name}-20261219.csv").open(
        encoding="utf-8", newline=""
    ) as src:
        return [
            {key: int(v) if v and key != "failed" else v for key, v in row.items()}
            for row in csv.DictReader(src)
        ]


def parts(row):
    return split_ticks({k: row[k + "_ticks"] for k in MARKS})


class WarmProfile(unittest.TestCase):
    def test_isolated_input(self):
        fragment = (ROOT / "tools" / "clock_warm34.ps1").read_text("ascii")
        frame = re.search(r"\$frame34 = ([0-9,]+)", fragment)
        self.assertIsNotNone(frame)
        self.assertEqual(
            bytes(map(int, frame[1].split(","))), b"NTC6\x01\x23" + bytes(range(1, 9))
        )
        self.assertEqual(fragment.count("= New-Request $frame34"), 1)
        self.assertNotRegex(
            fragment,
            r"(?i)\$(?:last|started|seen|budget|expected)\b|\[net\.|Start-Sleep|\.Send\(",
        )

    def test_profile_and_pre_send(self):
        cold, _ = pair("edge33")
        warm, other = pair("warm34")
        self.assertEqual(warm["warm_build_ticks"], 278423)
        self.assertEqual(warm["warm_checked_ticks"], 309517)
        self.assertEqual(other["warm_build_ticks"], "")
        a, b = parts(cold), parts(warm)
        self.assertEqual(b["profile"] - a["profile"], -56_807_200)
        self.assertEqual(b["dns"] - a["dns"], 13_000_600)
        self.assertEqual(b["frame"] - a["frame"], 40_065_600)
        self.assertEqual(100 * (warm["sent_ticks"] - cold["sent_ticks"]), -7_262_600)
        self.assertEqual(warm["rtt_ns"] - cold["rtt_ns"], -31_038_751)
        self.assertEqual(warm["hi_ns"] - cold["hi_ns"], -26_102_982)

    def test_all_limits_and_pair(self):
        rows = pair("warm34")
        self.assertEqual([x["sample"] for x in rows], [1, 2])
        for a in rows:
            self.assertEqual(sum(parts(a).values()), 100 * a["closed_ticks"])
            self.assertLess(a["written_ticks"], 12_000_000)
            self.assertLess(a["before_send_ns"], 1_290_000_000)
            self.assertLess(a["age_ns"], 1_250_000_000)
            self.assertEqual(a["valid"], 1)
            self.assertEqual(a["t2_minus_t1_ns"], a["hi_ns"] - a["reserve_ns"] - 1)
            self.assertEqual(a["upper_margin_ns"], 10**9 - a["hi_ns"])
            self.assertEqual(a["rtt_margin_ns"], 460_000_000 - a["rtt_ns"])
            self.assertGreater(a["rtt_margin_ns"], 0)
            self.assertTrue(
                0
                < a["lo_ns"]
                <= a["center_low_ns"]
                <= a["center_high_ns"]
                <= a["hi_ns"]
            )
            self.assertEqual(a["accepted"], a["upper_margin_ns"] >= 0)
        self.assertEqual([r["failed"] for r in rows], ["upper_ok", ""])
        self.assertEqual([r["accepted"] for r in rows], [0, 1])
        overlap = min(a["hi_ns"] for a in rows) - max(a["lo_ns"] for a in rows)
        self.assertEqual(overlap, 373_990_806)
        self.assertEqual(rows[1]["overlap_ns"], overlap)
        self.assertEqual(rows[1]["pair_accepted"], 0)

    def test_limit_of_profile_only(self):
        first, _ = pair("warm34")
        needed = required_savings(first["rtt_ns"], first["hi_ns"])
        self.assertEqual(needed, {"total_ns": 0, "before_source_ns": 11_165_836})
        # Even eliminating the entire remaining profile stage leaves a deficit.
        self.assertEqual(
            needed["before_source_ns"] - parts(first)["profile"], 3_168_236
        )
