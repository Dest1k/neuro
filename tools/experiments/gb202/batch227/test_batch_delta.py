# SPDX-License-Identifier: MIT
from fractions import Fraction
import json
from pathlib import Path
import sys
import unittest

here = Path(__file__).resolve().parent
sys.path.insert(0, str(here))
from batch_delta import decompose
from diagnose import describe


def sample(count=4, elapsed=8000, done=8):
    return dict(completed=done, timers={"stage": dict(calls=count, total_ns=elapsed)})


class Attribution(unittest.TestCase):
    def test_isolated_shifts(self):
        for other, frequency, cost in [(sample(2, 4000), Fraction(-1, 2), 0),
                                       (sample(4, 16000), 0, 1),
                                       (sample(2, 8000), Fraction(-3, 4), Fraction(3, 4))]:
            self.assertEqual(decompose(sample(), other)["stage"],
                             dict(frequency_us=frequency, cost_us=cost, delta_us=frequency+cost))

    def test_missing_or_invalid_data(self):
        for bad in [sample(True), sample(0), sample(elapsed=-1), sample(done=False),
                    sample(done=0), {}, {"completed": 1, "timers": {"x": {"calls": 1, "total_ns": 1}}}]:
            with self.assertRaises(ValueError):
                decompose(sample(), bad)

    def test_observed_pairs(self):
        rows = json.loads((here / "profiles.json").read_bytes())
        for x, y, expected in [("B40", "B41", -2.61754), ("B45", "B44", -4.91122)]:
            a, b = rows[x], rows[y]
            forward, back = describe(a, b), decompose(b, a)
            self.assertEqual(round(float(forward["run_batch"]["delta_us"]), 5), expected)
            for name, result in forward.items():
                direct = (Fraction(b["timers"][name]["total_ns"], b["completed"])
                          - Fraction(a["timers"][name]["total_ns"], a["completed"])) / 1000
                self.assertEqual(result["delta_us"], direct)
                self.assertEqual(result["frequency_us"] + result["cost_us"], direct)
                for key in result:
                    self.assertEqual(result[key], -back[name][key])
            with self.assertRaises(ValueError):
                describe(b, a)
            with self.assertRaises(ValueError):
                describe(dict(a, completed=a["completed"]+1), b)


if __name__ == "__main__":
    unittest.main()
