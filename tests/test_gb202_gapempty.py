"""Keep the GAPEMPTY1 comparisons paired and reject inconsistent synthetic telemetry."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from experiments.gb202.gapempty import DATA, replay, summarize


class TestGapEmpty(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = DATA.read_text(encoding="ascii")
        cls.groups = replay(cls.raw)

    def test_primary_effect_is_paired(self):
        self.assertEqual(
            {name: len(rows) for name, rows in self.groups.items()},
            {"main": 12, "timed": 6, "plain": 6},
        )
        main = summarize(self.groups["main"])
        result = main["empty-fast"]
        for key, ns, wins in (
            ("wait", -4975, 10),
            ("interval", 3874.75, 5),
            ("ack", 4449.5, 4),
        ):
            self.assertEqual(
                (result[key]["median_ns"], result[key]["faster"]), (ns, wins)
            )
        self.assertLess(main["empty"]["interval"], main["fast"]["interval"])

    def test_reopen_after_release(self):
        for blocks in self.groups.values():
            report = summarize(blocks)
            for kind, cancelled in (("base", 1), ("fast", 0), ("empty", 0)):
                self.assertEqual(report[kind]["next_indices"], [26 + cancelled])
                self.assertEqual(report[kind]["cancellations"], len(blocks) * cancelled)

    def test_control_before_any_recheck(self):
        pinned = summarize(self.groups["timed"])["empty-fast"]
        self.assertEqual(pinned["cold_panel"]["median_ns"], -18654373.5)
        self.assertEqual(pinned["cold_panel"]["faster"], 5)
        plain = summarize(self.groups["plain"])["empty-fast"]
        self.assertNotIn("wait", plain)
        for key in ("first", "interval"):
            self.assertGreater(plain[key]["empty_earlier_ns"], 0)
            self.assertLess(plain[key]["fast_earlier_ns"], 0)
        self.assertEqual(plain["interval"]["median_ns"], -13499.5)

    def test_reject_bad_frames(self):
        # The first block is base, FAST and EMPTY in that order.
        rows = self.raw.splitlines()
        for name, offset, column, bad in (
            ("out of order", 0, 5, "empty"),
            ("wrong worker", 1, 1, "other"),
            ("false resume", 6, 4, "1"),
            ("premature ack", 9, 6, "0"),
            ("no tiles", 9, 7, "0"),
            ("missing miss", 10, 9, "25"),
            ("changed renewal", 12, 5, "0"),
            ("entry after hold", 39, 3, "99999999999"),
            ("skipped attempt", 33, 1, "22"),
            ("cache expired", 15, 4, "0"),
            ("bad profile", 21, 8, "1"),
            ("uncertain", 40, 6, "1"),
            ("missing cancellation", 41, 5, "0"),
            ("resend", 41, 11, "1"),
            ("restart", 42, 2, "26"),
            ("extra on fast", 43 + 41, 5, "1"),
        ):
            with self.subTest(name=name):
                changed = rows.copy()
                fields = changed[offset].split()
                self.assertNotEqual(fields[column], bad)
                fields[column] = bad
                changed[offset] = " ".join(fields)
                with self.assertRaises(ValueError):
                    replay("\n".join(changed) + "\n")

    def test_truncated_or_duplicate(self):
        for tape in (self.raw[:-1], self.raw + self.raw, self.raw.split("\n", 43)[-1]):
            with self.assertRaises(ValueError):
                replay(tape)
