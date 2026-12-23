"""CPU-only tests for the timestamp decomposition."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gap_span import gap_span


class GapSpan(unittest.TestCase):
    def test_b37(self):
        self.assertEqual(gap_span(41_571_680, 602_668, 59_350_304),
                         ((17_175_956, 17_778_624), (0, 602_668)))

    def test_all_feasible_splits(self):
        for wait in range(1, 5):
            for read in range(5):
                for gap in range(wait, 10):
                    possible = [(tail, prefix) for prefix in range(read + 1)
                                for tail in range(gap + 1) if wait + tail + prefix == gap]
                    expected = tuple((min(col), max(col)) for col in zip(*possible))
                    self.assertEqual(gap_span(wait, read, gap), expected)

    def test_invalid(self):
        for args in ((1, 0, 0), (0, 1, 1), (2, 1, 1), (1, -1, 1), (1.0, 0, 1),
                     (True, 1, 1), (1, False, 1), (1, 0, True), (1, "1", 1)):
            with self.assertRaises(ValueError):
                gap_span(*args)


if __name__ == "__main__":
    unittest.main()
