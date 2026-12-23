"""Use one wall clock for a group of workers with distinct work."""
from copy import deepcopy
from fractions import Fraction
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from group_rate import group_rate


class GroupRateTests(unittest.TestCase):
    def setUp(self):
        self.ranks = ("0", "1")
        self.rows = {
            "0": dict(root="a", tiles=5, start_ns=1, end_ns=12, active_ns=7),
            "1": dict(root="b", tiles=3, start_ns=4, end_ns=13, active_ns=3),
        }

    def test_overlap_uses_full_span_not_sum_or_intersection(self):
        before = deepcopy(self.rows)
        actual = group_rate(self.ranks, self.rows)
        unit = 524288 * 10**9
        self.assertEqual(actual, dict(tiles=8, elapsed_ns=12, active_device_ns=10,
                                      active_hps=unit * (Fraction(5, 7) + 1),
                                      elapsed_hps=Fraction(unit * 8, 12)))
        self.assertIsInstance(actual["active_hps"], Fraction)
        self.assertIsInstance(actual["elapsed_hps"], Fraction)
        self.assertEqual(self.rows, before)

    def test_b21_local_counts(self):
        row = dict(root="fixture", tiles=188682240, start_ns=0,
                   end_ns=4892435899, active_ns=1106834380)
        actual = group_rate(("0",), {"0": row})
        self.assertAlmostEqual(float(actual["active_hps"] / 10**12), 89.3754621582)
        self.assertAlmostEqual(float(actual["elapsed_hps"] / 10**12), 20.2197507105)

    def test_four_workers_including_zero_completed_work(self):
        ranks = ("0", "1", "2", "3")
        rows = {r: dict(root=r, tiles=int(r), start_ns=0, end_ns=10**9,
                        active_ns=10**9) for r in ranks}
        actual = group_rate(ranks, rows)
        self.assertEqual(actual["elapsed_hps"], 6 * 524288)
        self.assertEqual(actual["active_hps"], actual["elapsed_hps"])

    def test_rejects_bad_samples(self):
        for update in (dict(root="a"), dict(root=""), dict(tiles=-1), dict(active_ns=0),
                       dict(active_ns=10), dict(start_ns=12, active_ns=1),
                       dict(start_ns=-1), dict(end_ns=4), dict(extra=1),
                       *({k: True} for k in self.rows["1"])):
            with self.subTest(update=update), self.assertRaises(ValueError):
                group_rate(self.ranks, {"0": self.rows["0"], "1": dict(self.rows["1"], **update)})
        for ranks in ((), ("1", "0"), ("0",), ("0", "1", "2"), list(self.ranks)):
            with self.subTest(ranks=ranks), self.assertRaises(ValueError):
                group_rate(ranks, self.rows)


if __name__ == "__main__":
    unittest.main()
