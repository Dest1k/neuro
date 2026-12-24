# SPDX-License-Identifier: MIT
import copy
from fractions import Fraction
import json
from pathlib import Path
import sys
import unittest

here = Path(__file__).resolve().parent
sys.path.insert(0, str(here))
from compare_cards import compare
from offsets import offsets


def rows(n=3):
    return [dict(rank=i, completed=n, prep=200, enqueue=40, sync=120,
                 batch=380, span=425 + i) for i in range(4)]


class TestOffsets(unittest.TestCase):
    def test_fractional_offset(self):
        a, b = rows(), rows()
        b[1].update(prep=100, enqueue=20, sync=160, batch=300, span=346)
        b.reverse()
        deltas = offsets(a, b)
        self.assertEqual(deltas[1], dict(host=Fraction(-120, 3000), wait=Fraction(40, 3000),
                                        other=0, outside=0, total=Fraction(-80, 3000),
                                        absorbed=Fraction(40, 3000)))
        self.assertEqual(offsets(b, a)[1]["absorbed"], 0)
        self.assertEqual(deltas[2]["total"], 0)
        b[2].update(sync=300, batch=440, span=447)
        self.assertEqual(offsets(a, b)[1]["absorbed"], Fraction(120, 3000))

    def test_scaling(self):
        a, b = rows(), rows()
        for row in b:
            for field in row.keys() - {"rank"}:
                row[field] *= 7
        self.assertTrue(all(not any(c.values()) for c in offsets(a, b).values()))

    def test_validation(self):
        for bad in (dict(rank=2), dict(rank=True), dict(span=1), dict(completed=0),
                    dict(sync=-1), dict(prep=1.5), dict(batch=300), dict(enqueue=False)):
            a = rows()
            a[0].update(bad)
            with self.assertRaises(ValueError):
                offsets(a, rows())
        with self.assertRaises(ValueError):
            offsets(rows(), rows()[1:])

    def test_snapshots(self):
        data = json.loads((here / "cards.json").read_bytes())
        ref = json.loads((here.parent / "batch227/profiles.json").read_bytes())
        output = compare(data, ref)
        all_cards = [c for pair in output.values() for c in pair.values()]
        self.assertEqual(len(all_cards), 8)
        self.assertTrue(all(c["total"] < 0 and c["outside"] < 0 for c in all_cards))
        self.assertEqual(sum(c["absorbed"] > 0 for c in all_cards), 4)
        self.assertEqual(sum(c["host"] < 0 for c in all_cards), 7)
        self.assertTrue(all(c["host"] + c["wait"] < 0 for c in all_cards))
        changed = copy.deepcopy(data)
        changed["B41"][0]["span"] += 1
        with self.assertRaises(ValueError):
            compare(changed, ref)


if __name__ == "__main__":
    unittest.main()
