# SPDX-License-Identifier: MIT
import json
from fractions import Fraction
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from spread import spread


def row(rank, n, a, b):
    return dict(rank=rank, completed=n, span_ns=a+b, disjoint_ns=dict(grant=a, batch=b))


def fixture():
    return [row(3, 5, 8000, 7000), row(2, 1, 2000, 1000),
            row(1, 2, 1000, 3000), row(0, 3, 1200, 4800)]


class CardSpread(unittest.TestCase):
    def test_signed_contribution_and_pooled_rate(self):
        for rows in (fixture(), reversed(fixture())):
            value = spread(rows)
            self.assertEqual(value["slow"], 2)
            self.assertEqual(value["fast"], 0)
            self.assertEqual(value["delta_us"], 1)
            self.assertEqual(value["by_stage_us"], dict(grant=Fraction(8, 5), batch=Fraction(-3, 5)))
            self.assertEqual(value["pooled_us"], Fraction(28, 11))

    def test_no_float_tie(self):
        a = 1 << 60
        data = [row(i, a, a, a+i) for i in range(4)]
        self.assertEqual(spread(data)["delta_us"], Fraction(3, 1000*a))
        self.assertEqual(spread(data)["slow"], 3)

    def test_published_samples(self):
        data = json.loads(Path(__file__).with_name("samples.json").read_bytes())
        expected = {"b40": (2, 1, 154.579, 3.557, 2.753, 0.591),
                    "b41": (1, 3, 151.146, 2.071, 2.307, -0.300),
                    "b43": (1, 3, 154.145, 7.355, 6.427, 0.673)}
        self.assertEqual(data.keys(), expected.keys())
        for name, rows in data.items():
            value = spread(rows)
            stages = value["by_stage_us"]
            self.assertEqual(sum(stages.values()), value["delta_us"])
            rates = (value["pooled_us"], value["delta_us"], stages["run_batch"], stages["claim"])
            self.assertEqual((value["slow"], value["fast"], *(round(float(r), 3) for r in rates)),
                             expected[name])

    def test_bad_card_or_partitions(self):
        for change in (dict(rank=2), dict(rank=True), dict(span_ns=1), dict(completed=0),
                       dict(completed=False), dict(disjoint_ns={"grant": 15000}),
                       dict(disjoint_ns={"grant": -1, "batch": 15001})):
            data = fixture()
            data[0].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                spread(data)
        with self.assertRaises(ValueError):
            spread(fixture()[:3])


if __name__ == "__main__":
    unittest.main()
