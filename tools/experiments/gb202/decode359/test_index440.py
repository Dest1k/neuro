# SPDX-License-Identifier: MIT
import unittest

if not __package__:
    from pathlib import Path
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from tools.experiments.gb202.live19.counter_bounds import counter_bounds
from tools.experiments.gb202.decode359.index440 import SampleIndex


def neighboring_ticks(samples):
    ticks = {0}
    for stamp, _ in samples:
        ticks.update((stamp - 1, stamp, stamp + 1))
    ticks.add(max(stamp for stamp, _ in samples) + 2)
    return sorted(tick for tick in ticks if tick >= 0)


class TestIndex440(unittest.TestCase):
    def assert_same_bounds(self, index, samples, start, end):
        try:
            expected = counter_bounds(
                samples, start, end, read_before_stamp=True)
        except ValueError:
            with self.assertRaises(ValueError):
                index.bounds(start, end)
        else:
            self.assertEqual(index.bounds(start, end), expected)

    def test_exact_matches_and_neighboring_ticks(self):
        sample_sets = [
            [(0, 0), (1, 1), (2, 2), (3, 3), (4, 4), (5, 5)],
            [(0, 0), (5, 5), (6, 5), (20, 9), (21, 9),
             (100, 20), (101, 25), (300, 40)],
            [(10, 3), (11, 3), (12, 4), (40, 10),
             (41, 12), (100, 30)],
            [(2, 7), (5, 7), (9, 7), (20, 7), (30, 7)],
            [(0, 0), (10, 5)],
        ]
        for sample_set_index, samples in enumerate(sample_sets):
            index = SampleIndex(samples)
            ticks = neighboring_ticks(samples)
            for start in ticks:
                for end in ticks:
                    if start >= end:
                        continue
                    with self.subTest(
                            sample_set=sample_set_index,
                            start=start, end=end):
                        self.assert_same_bounds(
                            index, samples, start, end)

    def test_exact_known_lower_and_upper(self):
        samples = [
            (0, 0), (10, 5), (20, 7), (30, 9), (40, 20), (50, 30),
        ]
        index = SampleIndex(samples)
        for start, end, expected in (
            (5, 35, (2, 30)),
            (9, 31, (2, 30)),
            (10, 30, (0, 25)),
            (1, 11, (0, 9)),
        ):
            with self.subTest(start=start, end=end):
                self.assertEqual(index.bounds(start, end), expected)
                self.assertEqual(
                    counter_bounds(
                        samples, start, end, read_before_stamp=True),
                    expected,
                )

    def test_immutable_snapshot_after_source_mutation(self):
        source = [
            [0, 0], [10, 5], [20, 7], [30, 9], [40, 20], [50, 30],
        ]
        expected = counter_bounds(
            source, 5, 35, read_before_stamp=True)
        index = SampleIndex(source)

        source[0][0] = -9
        source[1][1] = 999
        source[2][0] = 21
        source[3][1] = -5
        source.append([60, 100])
        source.reverse()
        self.assertEqual(index.bounds(5, 35), expected)

        source.clear()
        self.assertEqual(index.bounds(5, 35), expected)
        self.assertEqual(
            index.bounds(10, 30),
            counter_bounds(
                [(0, 0), (10, 5), (20, 7), (30, 9),
                 (40, 20), (50, 30)],
                10, 30, read_before_stamp=True),
        )

    def test_constructor_validation(self):
        invalid = [
            ("empty", []),
            ("one", [(0, 0)]),
            ("not_sequence", True),
            ("pair_length", [(0, 0), (1, 1, 2)]),
            ("second_pair_length", [(0, 0), [1]]),
            ("stamp_type", [("0", 0), (1, 1)]),
            ("count_type", [(0, 0), (1, 1.0)]),
            ("stamp_bool", [(True, 0), (1, 1)]),
            ("count_bool", [(0, True), (1, 1)]),
            ("negative_stamp", [(-1, 0), (1, 1)]),
            ("negative_count", [(0, -1), (1, 1)]),
            ("equal_times", [(0, 0), (0, 1)]),
            ("reverse_times", [(2, 0), (1, 1)]),
            ("reverse_count", [(0, 1), (1, 0)]),
        ]
        for name, samples in invalid:
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    SampleIndex(samples)
                with self.assertRaises(ValueError):
                    counter_bounds(
                        samples, 0, 3, read_before_stamp=True)

    def test_bounds_validation(self):
        samples = [(0, 0), (10, 5), (20, 6), (30, 9)]
        index = SampleIndex(samples)
        invalid = [
            (-1, 1), (0, 0), (1, 1), (2, 1),
            (0, 1.0), (0.0, 1), ("0", 1), (0, "1"),
            (True, 2), (0, True), (False, 2), (None, 2),
        ]
        for start, end in invalid:
            with self.subTest(start=start, end=end):
                with self.assertRaises(ValueError):
                    index.bounds(start, end)
                with self.assertRaises(ValueError):
                    counter_bounds(
                        samples, start, end, read_before_stamp=True)


if __name__ == "__main__":
    unittest.main()
