import unittest

from indexer_steps import MIB, Shape, compare, query_slices, shapes


class TestIndexerSteps(unittest.TestCase):
    def test_tail(self):
        for length, expected in ((32768, 668), (65536, 3448)):
            rows = compare(length)
            self.assertEqual(sum(r[1] for r in rows), expected)
            self.assertTrue(all(r[0] == r[1] for r in rows))
            self.assertEqual(rows[-1][2:4], (length - 64, 4032))

    def test_splitting_ratio_two(self):
        self.assertEqual(list(shapes(32768, 256, 2)), list(shapes(32768, 512, 2)))
        parts = [s for s in shapes(65536, 256) if s.end == 65472]
        self.assertEqual([s.queries for s in parts], [2050, 1982])
        self.assertEqual([s.segment_mib for s in parts], [256, 248])
        for length in (65536, 131072, 524288, 1048576):
            for cap in (256, 512):
                rows = list(shapes(length, cap))
                self.assertEqual(sum(s.queries for s in rows), length - 64)
                self.assertLessEqual(max(s.size for s in rows), cap * MIB)

    def test_ratio_one_full_step_and_tail(self):
        self.assertEqual([s.queries for s in query_slices(16384, 4096, 256, 1)], [4096])
        self.assertEqual([s.queries for s in query_slices(20480, 4096, 256, 1)], [3276, 820])
        for cap, sizes in ((512, [4032]), (256, [2052, 1980])):
            parts = [s for s in shapes(32768, cap, 1) if s.end == 32704]
            self.assertEqual([s.queries for s in parts], sizes)
            self.assertEqual(sum(s.size for s in parts), 4032 * 32704 * 4)
            self.assertEqual(sum(s.token_to_seq_bytes for s in parts), 130816 * len(sizes))

    def test_short_replay_keeps_full_context_width(self):
        for cap in (512, 256):
            step, = query_slices(32704, 128, cap, 1)
            self.assertEqual(step.size, 128 * 32704 * 4)
            self.assertEqual(step.token_to_seq_bytes, 130816)
            self.assertEqual(step.segment_mib, 16)

    def test_reject_invalid(self):
        for args in ((32704, True), (32704, 4097), (127, 128), (0, 0), (32704, 128, 256, 0)):
            with self.assertRaises(ValueError):
                list(query_slices(*args))
        for value in (True, 1, 0, 1048577, 8192.0):
            with self.assertRaises(ValueError):
                list(shapes(value))
        self.assertIsNone(Shape(1, 1, 1).segment_mib)


if __name__ == "__main__":
    unittest.main()
