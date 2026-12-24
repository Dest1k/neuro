# SPDX-License-Identifier: MIT
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from silence import silence


class Silence(unittest.TestCase):
    def test_equal_rate_and_different_stalling(self):
        # Same count, first and last arrival, and mean gap.
        regular, stall = [20] * 10, [5] * 9 + [155]
        self.assertEqual(silence(regular, 50)["excess_ns"], 0)
        self.assertEqual(silence(stall, 50)["excess_ns"], 105)
        self.assertEqual(silence(stall, 50)["fraction"], 105 / 200)

    def test_discrete_time_reference(self):
        g = [0, 3, 10, 0, 7]
        for tau in range(12):
            direct = sum(1 for gap in g for tick in range(gap) if tick >= tau)
            self.assertEqual(silence(g, tau)["excess_ns"], direct)
        self.assertIsNone(silence([0], 10)["fraction"])

    def test_bad_evidence(self):
        for gaps, tau in [([], 1), ([1, -1], 0), ([True], 1), ([1], -1)]:
            with self.assertRaises(ValueError):
                silence(gaps, tau)


if __name__ == "__main__":
    unittest.main()
