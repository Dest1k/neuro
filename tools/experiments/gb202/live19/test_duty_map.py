"""Check interval coverage and exact changes in useful work per second."""

from fractions import Fraction
from itertools import product
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from duty_map import duty_map
from phase_parts import phase_parts
from rate_parts import rate_parts

MARKS = dict(begin=0, warm=1, done=4, request=3, settled=6,
             grant=7, resume=8, final=10, stop=11, end=12)


class Timing(unittest.TestCase):
    def test_overlap_gap_and_ties(self):
        for done, request in product(range(2, 7), range(1, 7)):
            marks = dict(MARKS, done=done, request=request)
            expected = dict(startup=1, active=2, pre_gap=0, demand_idle=0,
                            grant_wait=1, readmit=1, exit=1, join=1)
            # Classify individual ticks up to settled. Work already in
            # flight takes priority over an overlapping demand signal.
            for tick in range(1, 6):
                if tick < done:
                    expected["active"] += 1
                elif tick < request:
                    expected["pre_gap"] += 1
                else:
                    expected["demand_idle"] += 1
            self.assertEqual(duty_map(marks), expected)
            shifted = {key: value + 2**64 for key, value in marks.items()}
            self.assertEqual(duty_map(shifted), expected)

    def test_no_idle(self):
        marks = dict(begin=0, warm=0, done=1, request=1, settled=1,
                     grant=1, resume=1, final=2, stop=2, end=2)
        phases = duty_map(marks)
        self.assertEqual(phases["active"], 2)
        self.assertEqual(sum(phases.values()), 2)

    def test_shape_and_order(self):
        for invalid in [None, {}, dict(MARKS, other=0), dict(MARKS, begin=2),
                        dict(MARKS, done=1), dict(MARKS, done=7),
                        dict(MARKS, request=0), dict(MARKS, request=7),
                        dict(MARKS, grant=5), dict(MARKS, resume=6),
                        dict(MARKS, final=8), dict(MARKS, stop=9),
                        dict(MARKS, end=10)]:
            with self.assertRaises(ValueError):
                duty_map(invalid)
        for key, value in product(MARKS, (False, 1.0, -1, "1")):
            with self.assertRaises(ValueError):
                duty_map({**MARKS, key: value})


class Effects(unittest.TestCase):
    def test_shares_and_reversal(self):
        a = duty_map(MARKS)
        b = duty_map(dict(MARKS, request=5, done=3, end=15))
        for x, y in ((0, 0), (0, 53), (2**60 + 1, 35)):
            parts = phase_parts(x, a, y, b)
            self.assertEqual(set(parts), set(a) - {"active"})
            self.assertTrue(all(type(v) is Fraction for v in parts.values()))
            self.assertEqual(phase_parts(y, b, x, a),
                             {k: -v for k, v in parts.items()})
            ma = dict(work=x, active_ns=a["active"], elapsed_ns=sum(a.values()))
            mb = dict(work=y, active_ns=b["active"], elapsed_ns=sum(b.values()))
            self.assertEqual(sum(parts.values()), rate_parts(ma, mb)["duty_effect"])
            avg = (Fraction(x, 5) + Fraction(y, 4)) * 500_000_000
            self.assertEqual(parts["pre_gap"], -Fraction(2, 15) * avg)
            self.assertEqual(parts["startup"], Fraction(1, 60) * avg)

    def test_invalid_inputs(self):
        a = duty_map(MARKS)
        for bad in (None, {}, dict(a, other=0), dict(a, active=0),
                    dict(a, join=-1), dict(a, exit=False), dict(a, startup=1.0)):
            for pair in ((a, bad), (bad, a)):
                with self.assertRaises(ValueError):
                    phase_parts(1, pair[0], 1, pair[1])
        for bad in (False, -1, None, 1.0):
            for x, y in ((bad, 0), (0, bad)):
                with self.assertRaises(ValueError):
                    phase_parts(x, a, y, a)


if __name__ == "__main__":
    unittest.main()
