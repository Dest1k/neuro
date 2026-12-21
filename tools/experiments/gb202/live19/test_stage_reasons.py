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

    def test_history_can_advance_only_before_cutoff(self):
        sample = self.sample(admitted=30, unknown=7, pending=2)
        self.assertEqual(stage_reasons(*sample, self.floor, self.last), [])
        # An older sealed trace cannot import growth retroactively.
        with self.assertRaises(ValueError):
            validate_open(*sample, self.pid, self.gen, floor=self.floor,
                          reconciled=self.bind)

    def test_regression_even_above_old_floor(self):
        self.floor.update(admitted=16, unknown=2)
        for count in (0, 2, 4):
            self.assertEqual(self.reasons(admitted=30, unknown=count), ["unknown_reset"])

    def test_each_open_observation_must_extend_its_predecessor(self):
        # All snapshots balance and every other cumulative counter advances.
        for first, middle, final in ((4, 6, 9), (4, 6, 4), (6, 4, 6)):
            with self.subTest(history=(first, middle, final)):
                floor = dict(self.floor, unknown=first, completed=20 - first)
                last = dict(self.last, admitted=30, completed=30 - middle, active=0,
                            refused=4, unknown=middle)
                sample = self.sample(admitted=40, active=0, refused=5, unknown=final)
                expected = [] if first <= middle <= final else ["unknown_reset"]
                self.assertEqual(stage_reasons(*sample, floor, last), expected)

    def test_independent_failures_preserved(self):
        row, begin, end = self.sample(interval=[2500, 10000], revision=9,
                                      pending=1, admitted=22, unknown=7, refused=2)
        copy = dict(row)
        self.assertEqual(stage_reasons(row, begin, end, self.floor, self.last),
                         ["closed", "revision",
                          "admitted_regression", "completed_regression", "refused_regression"])
        self.assertEqual(row, copy)

    def test_freshness_limits(self):
        self.assertEqual(self.reasons(begin=2000), ["stale"])
        self.assertEqual(self.reasons(begin=2001, duration=49_999_999), [])
        self.assertEqual(self.reasons(duration=50_000_000), ["slow"])

    def test_intermediate_read_cannot_hide_a_break(self):
        self.last.update(at=900, revision=9, interval=[800, 950])
        self.assertEqual(self.reasons(), ["closed", "revision", "stale"])


if __name__ == "__main__":
    unittest.main()
