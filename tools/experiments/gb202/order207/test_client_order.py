"""Offline cross-checks using only offsets from the first client start."""
import json
from pathlib import Path
import sys
import unittest

here = Path(__file__).resolve().parent
sys.path.insert(0, str(here))
from client_order import client_order


class BoundaryTests(unittest.TestCase):
    def setUp(self):
        pair = json.loads((here / "pair205.json").read_bytes())
        self.a, self.b = pair["A39"], pair["B39"]

    def test_reverse(self):
        result = client_order(self.a, self.b)
        self.assertFalse(result["matched"])
        self.assertEqual(result["body_gap_ns"], (178397356, 308261591))
        for field in self.a[0]:
            self.assertEqual(result["order_a"][field], (1, 2))
            self.assertEqual(result["order_b"][field], (2, 1))
        self.assertTrue(client_order(self.a, self.b[::-1])["matched"])

    def test_group(self):
        def summary(x):
            start = min(r["start"] for r in x)
            first = min(r["content_first"] for r in x)
            end = max(r["finish"] for r in x)
            return first - start, end - start

        a, b = map(summary, (self.a, self.b))
        self.assertEqual((b[0] - a[0], b[1] - a[1]), (152464097, -61313574))

    def test_single_flip_or_tie(self):
        x = [{f: 10*i + j for i, f in enumerate(self.a[0])} for j in (1, 2)]
        for field in x[0]:
            other = [r.copy() for r in x]
            other[0][field] += 2
            self.assertFalse(client_order(x, other)["matched"])
            self.assertTrue(client_order(other, other)["matched"])
            other[0][field] -= 1
            self.assertIsNone(client_order(x, other)["order_b"][field])
            self.assertFalse(client_order(other, other)["matched"])

    def test_invalid(self):
        for bad in [None, self.a[:1], [{}, self.a[1]]]:
            with self.assertRaises(ValueError):
                client_order(bad, self.b)
        for value in (True, 1.0, -1, self.b[0]["finish"] + 1):
            with self.assertRaises(ValueError):
                client_order(self.a, [dict(self.b[0], body=value), self.b[1]])


if __name__ == "__main__":
    unittest.main()
