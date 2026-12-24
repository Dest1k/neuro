# SPDX-License-Identifier: MIT
import json
from pathlib import Path
import sys
import unittest

here = Path(__file__).resolve().parent
sys.path.insert(0, str(here))
from compare import COUNTS, parse, summary
from paired_phase import paired_phase
from fractions import Fraction


class TestABBA(unittest.TestCase):
    def test_orders_and_mad(self):
        rows = list(zip("ABBABAAB", (9, 8, 6, 8, 2, 1, 2, 4), [2]*8))
        r = paired_phase(rows)
        self.assertEqual(r, dict(blocks=2, faster=1, median_ns=0, mad_ns=Fraction(3, 4),
                                 ab_ns=Fraction(1, 4), ba_ns=Fraction(-1, 4)))

    def test_no_incomplete_or_unbalanced_blocks(self):
        a, b = ("A", 3, 5), ("B", 2, 5)
        for rows in ([], [a, b], [a, b, a, b], [a, b, b, ("A", 3, 4)],
                     [a, b, b, ("A", True, 5)], [a, b, b, ("A", 0, 5)]):
            with self.assertRaises(ValueError):
                paired_phase(rows)

    def test_parse(self):
        sample = "".join(f"{key} {n} 42\n" for key,n in COUNTS.items()) + "digest " + "1"*64
        self.assertEqual(len(parse(sample)["ns"]), len(COUNTS))
        for bad in (sample[:-1], sample + "\nresume 279 1", sample.replace("cold 1", "cold 2"),
                    sample.replace("resume 279 42", "resume 279 0")):
            with self.assertRaises(ValueError):
                parse(bad)

    def test_same_outputs_across_processes(self):
        rows = json.loads((here / "samples.json").read_bytes())
        self.assertEqual(summary(rows)["resume"]["blocks"], 10)
        rows[0]["digest"] = "0"*64
        with self.assertRaises(ValueError):
            summary(rows)


if __name__ == "__main__":
    unittest.main()
