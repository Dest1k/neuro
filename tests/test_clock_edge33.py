"""Synthetic timing and captured aggregate replay. No socket or clock access."""

import csv
import unittest
from pathlib import Path

from tools.clock_edge33 import MARKS, required_savings, split_ticks


class EdgeTiming(unittest.TestCase):
    def test_partial_error(self):
        parts = split_ticks(
            {"read": 10, "frame": 100, "profile": 150, "failed": 175, "closed": 183}
        )
        self.assertEqual(parts["frame"], 9000)
        self.assertIsNone(parts["dns"])
        self.assertIsNone(parts["written"])
        self.assertEqual(parts["partial"], 2500)
        self.assertEqual(parts["closed"], 800)
        self.assertIsNone(split_ticks({"failed": 50})["closed"])

    def test_missing_and_reversed(self):
        for bad in (
            {},
            {"read": 10},
            {"frame": 3, "failed": 4},
            {"read": 11, "failed": 10},
            {"failed": 130, "closed": 110},
            {"failed": -1},
            {"failed": True},
            {"extra": 0},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                split_ticks(bad)

    def test_exact_limits(self):
        for excess, needed in [(-1, 0), (0, 0), (1, 1)]:
            s = required_savings(460_000_000 + excess, 1_000_000_000 + excess)
            self.assertEqual(s, {"total_ns": needed, "before_source_ns": needed})
        self.assertEqual(
            required_savings(460_000_001, 999_999_999)["before_source_ns"], 0
        )
        self.assertEqual(required_savings(459_999_999, 1_000_000_001)["total_ns"], 0)
        with self.assertRaises(ValueError):
            required_savings(0, 0)

    def test_series(self):
        file = (
            Path(__file__).resolve().parents[1] / "docs/gb202-clockedge33-20261219.csv"
        )
        with file.open(encoding="utf-8", newline="") as src:
            records = list(csv.DictReader(src))
        self.assertEqual(len(records), 2)
        spans = []
        rows = []
        for rec in records:
            a = {k: int(v) for k, v in rec.items() if k != "failed" and v}
            rows.append(a)
            parts = split_ticks({k: a[k + "_ticks"] for k in MARKS})
            self.assertEqual(sum(parts.values()), a["closed_ticks"] * 100)
            self.assertLess(a["written_ticks"], 12_000_000)
            self.assertLess(a["before_send_ns"], 1_290_000_000)
            self.assertLess(a["age_ns"], 1_250_000_000)
            spans.append(parts)
            self.assertEqual(
                a["hi_ns"] - a["lo_ns"],
                a["rtt_ns"] - a["server_span_ns"] + 1 + 2 * a["reserve_ns"],
            )
            checks = {
                "rtt": a["rtt_ns"] <= 460_000_000,
                "upper_ok": a["hi_ns"] <= 1_000_000_000,
            }
            self.assertEqual(
                rec["failed"], "|".join(k for k, v in checks.items() if not v)
            )
            self.assertEqual(a["accepted"], int(all(checks.values())))
            self.assertTrue(
                0
                < a["lo_ns"]
                <= a["center_low_ns"]
                <= a["center_high_ns"]
                <= a["hi_ns"]
            )
        overlap = min(a["hi_ns"] for a in rows) - max(a["lo_ns"] for a in rows)
        self.assertEqual(overlap, rows[1]["overlap_ns"])
        self.assertGreater(overlap, 0)
        self.assertEqual(rows[1]["pair_accepted"], 0)
        first = rows[0]
        self.assertEqual(
            required_savings(first["rtt_ns"], first["hi_ns"]),
            {"total_ns": 13_519_124, "before_source_ns": 37_268_818},
        )
        self.assertEqual(first["hi_ns"] - spans[0]["dns"], 1_013_326_018)
        profile_difference = spans[0]["profile"] - spans[1]["profile"]
        self.assertEqual(profile_difference, 64_228_500)
        self.assertEqual(first["hi_ns"] - profile_difference, 973_040_318)
        self.assertEqual(first["rtt_ns"] - profile_difference, 409_290_624)
