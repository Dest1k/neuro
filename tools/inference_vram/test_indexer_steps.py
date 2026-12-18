import unittest

from indexer_steps import MIB, Shape, compare, shapes


class TestIndexerSteps(unittest.TestCase):
    def test_tail(self):
        for length, expected in ((32768, 668), (65536, 3448)):
            rows = compare(length)
            self.assertEqual(sum(r[1] for r in rows), expected)
            self.assertTrue(all(r[0] == r[1] for r in rows))
            self.assertEqual(rows[-1][2:4], (length - 64, 4032))

    def test_splitting(self):
        self.assertEqual(list(shapes(32768, 256)), list(shapes(32768)))
        parts = [s for s in shapes(65536, 256) if s.end == 65472]
        self.assertEqual([s.queries for s in parts], [2050, 1982])
        self.assertEqual([s.segment_mib for s in parts], [256, 248])
        for length in (65536, 131072, 524288, 1048576):
            for cap in (256, 512):
                rows = list(shapes(length, cap))
                self.assertEqual(sum(s.queries for s in rows), length - 64)
                self.assertLessEqual(max(s.size for s in rows), cap * MIB)

    def test_reject_invalid(self):
        for value in (True, 1, 0, 1048577, 8192.0):
            with self.assertRaises(ValueError):
                list(shapes(value))
        self.assertIsNone(Shape(1, 1, 1).segment_mib)


if __name__ == "__main__":
    unittest.main()
