"""Prevent the DRAIN3 analysis from crediting a premature or failed attempt."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from experiments.gb202 import proof_drain3 as d3


class Drain3Tests(unittest.TestCase):
    def test_reference(self):
        a, b = d3.summarize(d3.archived())
        for row in (a, b):
            self.assertEqual(
                (row["success"], row["fatal"], row["cancelled"]), (30, 20, 20)
            )
        self.assertEqual(a["write_to_seen_ns"][1], 1_181_803)
        self.assertEqual(a["write_to_ack_ns"][1], 12_719_185)
        self.assertEqual(b["write_to_ack_ns"][1], 12_102_333)
        self.assertEqual(b["verify_ns"][1], 1_910_855)

    def test_early_ack_and_failed_verdict(self):
        for name, change in [
            ("first", lambda row: {"ack": row["verify_in"]}),
            ("bad_late_first", lambda row: {"fatal": 0, "cancelled": 1}),
            ("bad_late_second", lambda row: {"ack": row["settled"]}),
            ("late_second", lambda row: {"tiles": 256}),
            ("bad_second", lambda row: {"next": 1}),
            ("replace_first", lambda row: {"verify_out": row["pre_verify"]}),
            ("burst_second", lambda row: {"lines": 4}),
        ]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                data = d3.archived()
                r = next(r for r in data if r["name"] == name)
                r.update(change(r))
                d3.summarize(data)

    def test_missing_and_duplicate(self):
        rows = d3.archived()
        for bad in (rows[:-1], rows + [rows[0]], [rows[1], *rows[1:]]):
            with self.assertRaises(ValueError):
                d3.summarize(bad)


if __name__ == "__main__":
    unittest.main()
