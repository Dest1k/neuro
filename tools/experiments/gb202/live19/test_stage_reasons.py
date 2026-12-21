"""Synthetic open, closed and changing gateway snapshots. CPU only."""
from pathlib import Path
import sys
import unittest

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here), str(here.parent / "isolate64")]
from stage_reasons import stage_reasons
from gateway_witness3 import check
from phases import validate_open


class AdmissionTests(unittest.TestCase):
    def setUp(self):
        self.pid, self.gen = 42, "a" * 32
        self.floor = dict(at=1000, admitted=20, completed=14, active=0, pending=0,
                          refused=3, revision=8, unknown=6, open=True)
        self.last = dict(self.floor, at=2000, admitted=23, completed=15, active=2)
        self.bind = (self.pid, self.gen, self.floor["at"], self.floor["unknown"])

    def sample(self, begin=3000, duration=100, **fields):
        row = dict(self.last, pid=self.pid, generation=self.gen, interval=None,
                   at=begin+1)
        del row["open"]
        row.update(fields)
        if "completed" not in fields:
            row["completed"] = row["admitted"] - row["active"] - row["unknown"]
        end = begin + duration
        check(row, self.pid, self.gen, begin, end)
        return row, begin, end

    def reasons(self, **fields):
        return stage_reasons(*self.sample(**fields), self.floor, self.last)

    def test_active_is_eligible_for_drain_only(self):
        sample = self.sample(admitted=26, active=3)
        validate_open(*sample, self.pid, self.gen, floor=self.floor, reconciled=self.bind)
        self.assertEqual(stage_reasons(*sample, self.floor, self.last), [])

    def test_history_changes_both_ways(self):
        for count, reason in [(0, "unknown_reset"), (4, "unknown_reset"), (7, "unknown_growth")]:
            with self.subTest(count=count):
                sample = self.sample(admitted=30, unknown=count)
                self.assertEqual(stage_reasons(*sample, self.floor, self.last), [reason])
                with self.assertRaises(ValueError):
                    validate_open(*sample, self.pid, self.gen, floor=self.floor,
                                  reconciled=self.bind)

    def test_independent_failures_preserved(self):
        row, begin, end = self.sample(interval=[2500, 10000], revision=9,
                                      pending=1, admitted=22, unknown=7, refused=2)
        copy = dict(row)
        self.assertEqual(stage_reasons(row, begin, end, self.floor, self.last),
                         ["closed", "revision", "unknown_growth", "pending",
                          "admitted_regression", "completed_regression", "refused_regression"])
        self.assertEqual(row, copy)

    def test_freshness_limits(self):
        self.assertEqual(self.reasons(begin=2000), ["stale"])
        self.assertEqual(self.reasons(begin=2001, duration=49_999_999), [])
        self.assertEqual(self.reasons(duration=50_000_000), ["slow"])


if __name__ == "__main__":
    unittest.main()
