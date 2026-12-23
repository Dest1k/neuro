"""Client gaps describe transport fragments, not individual model tokens."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stream_cost import stream_cost


class StreamCost(unittest.TestCase):
    def test_equal_peaks(self):
        gaps = [10, 1, 10, 2]
        self.assertEqual(stream_cost(gaps),
                         dict(count=4, total_ns=23, median_ns=6, max_ns=10,
                              rest_ns=13, early_ns=11, late_ns=12))
        self.assertEqual(gaps, [10, 1, 10, 2])

    def test_odd(self):
        self.assertEqual(stream_cost([7, 3, 5]),
                         dict(count=3, total_ns=15, median_ns=5, max_ns=7,
                              rest_ns=8, early_ns=7, late_ns=8))

    def test_invalid(self):
        for bad in ([], [1, 2], [1, True, 2], [1, 2, 0], [1, 2, -1],
                    [1, 2, 1.5], (1, 2, 3)):
            with self.assertRaises(ValueError):
                stream_cost(bad)


if __name__ == "__main__":
    unittest.main()
