"""Pure in-memory tests for the GB202 launch window."""

from pathlib import Path
from functools import partial
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from experiments.gb202.launch_pulses import launch_pulses, verify_launch_pulses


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


class LaunchReadbackTests(unittest.TestCase):
    start = 3_440_000_000
    bound = start + 30_002_000
    observed = start + 320_000_000

    def setUp(self):
        self.full = tuple(self.start + ms * 1_000_000 for ms in range(50, 320, 10))
        self.record = list(self.full[:5])

    def check(self, record, full):
        verify_launch_pulses(self.start, self.bound, full, observed_ns=self.observed,
                             recorded_ns=record)

    def test_exact_record_excludes_boundary(self):
        self.assertEqual(self.full[5], self.start + 100_000_000)
        self.check(self.record, self.full)
        self.check([], self.full[5:])
        self.assertEqual(len(self.full), 27)

    def test_used_heartbeat_alone_does_not_prove_exact_capture(self):
        a, b, c, d, used = self.record
        for record in ([b, c, d, used], [a + 1, b, c, d, used],
                       [a, b, c, c, d, used], [a, c, b, d, used],
                       self.record + [self.full[5]], self.record[:-1]):
            with self.subTest(record=record), self.assertRaises(ValueError):
                self.check(record, self.full)

    def test_record_types_and_missing_source(self):
        for record in (None, tuple(self.record), [float(self.record[0]), *self.record[1:]]):
            with self.subTest(record=record), self.assertRaises(ValueError):
                self.check(record, self.full)
        with self.assertRaises(ValueError):
            self.check([], None)

    def test_late_trace_corruption_rejects_matching_record(self):
        for extra in (self.full[-1], self.observed, True):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                self.check(self.record, self.full + (extra,))


if __name__ == "__main__":
    unittest.main()
