"""Pure in-memory tests for the GB202 launch window."""

from pathlib import Path
from functools import partial
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from experiments.gb202.launch_pulses import launch_pulses


select = partial(launch_pulses, observed_ns=10**16)


class LaunchPulseTests(unittest.TestCase):
    def test_strict_end_on_original_clock(self):
        start = 10**15
        bound = start + 56_000_000
        last = start + 99_999_999
        self.assertEqual(select(start, bound, [last, last+1, last+2]), [last])
        with self.assertRaises(ValueError):
            select(start, last+1, [])

    def test_no_interpolation_or_replacement_of_bound(self):
        self.assertEqual(select(1, 2, []), [])
        self.assertEqual(select(1, 2, [100_000_001]), [])
        self.assertEqual(select(1, 2, (10, 70_000_000)), [10, 70_000_000])

    def test_preserve_full_capture_for_later_checks(self):
        start = 10**15
        bound = start + 56_000_000
        saved = list(range(bound + 10_000_000, start + 7_500_000_000, 10_000_000))
        original = saved.copy()
        selected = select(start, bound, saved)
        self.assertEqual(len(original), 744)
        self.assertEqual(selected, original[:4])
        selected.clear()
        self.assertEqual(saved, original)

    def test_validate_late_samples_before_selecting(self):
        for observed in (None, True, 2, 100_000_004, 100_000_005):
            with self.subTest(observed=observed), self.assertRaises(ValueError):
                launch_pulses(1, 2, [10, 100_000_005], observed_ns=observed)

    def test_reject_ambiguous_clocks_or_order(self):
        for start, bound in [(0, 1), (1, 1), (2, 1), (True, 2), (1, 2.0)]:
            with self.subTest(start=start, bound=bound), self.assertRaises(ValueError):
                select(start, bound, [])
        for samples in ([2], [3, 3], [4, 3], [True], [4.0], None, "49", [100_000_100, 5]):
            with self.subTest(samples=samples), self.assertRaises(ValueError):
                select(1, 2, samples)


if __name__ == "__main__":
    unittest.main()
