# SPDX-License-Identifier: MIT
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from joint_pair import compare
from split_stall import split


class SplitStall(unittest.TestCase):
    def test_all_boundaries(self):
        stamps = [2, 2, 7, 9, 15]
        for threshold in (0, 2, 4, 6):
            ticks = [t for t in range(2, 15)
                     if t - max(x for x in stamps if x <= t) >= threshold]
            for body in range(17):
                for first in range(body, 17):
                    self.assertEqual(split(stamps, threshold, body, first),
                                     (sum(t < body for t in ticks),
                                      sum(body <= t < first for t in ticks),
                                      sum(t >= first for t in ticks)))

    def test_invalid(self):
        for args in (([0], 1, 0, 1), ([1, 0], 1, 0, 1), ([0, True], 0, 1, 2),
                     ([0, 1], -1, 0, 1), ([0, 1], 0, 3, 2), ([0, 1], 0, False, 2)):
            with self.assertRaises(ValueError):
                split(*args)

    @unittest.skipUnless(os.getenv("JOINT242_ROOT"), "requires closed pair archives")
    def test_closed_pair(self):
        rows = compare(os.environ["JOINT242_ROOT"])
        for name, total in (("A42", 675193236), ("B48", 375380784)):
            r = rows[name]
            self.assertEqual((r["excess_before_second_body_ns"], r["excess_second_body_to_first_text_ns"],
                              r["excess_after_second_first_text_ns"]), (0, total, 0))


if __name__ == "__main__":
    unittest.main()
