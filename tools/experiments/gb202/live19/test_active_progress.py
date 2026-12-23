"""Regression cases for a staggered warmup. No devices or workload."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from active_progress import active_progress


class ProgressTests(unittest.TestCase):
    def test_one_post_completion_row_per_worker_is_not_ready(self):
        for done, first in ((577621144, 591660000), (567816093, 592861000)):
            markers = {20: (5, done)}
            rows = [(40000000 + 50000000 * n, 0, 1000) for n in range(11)]
            rows.append((first, 1, 1000))
            self.assertFalse(active_progress(rows, markers, 20, 32, 633417000))
            rows.append((first + 50000000, 2, 1000))
            self.assertFalse(active_progress(rows, markers, 20, 32, 633417000))
            self.assertTrue(active_progress(rows, markers, 20, 33, 700000000))

    def test_current_phase_only(self):
        rows = [(11, 0, 1000), (12, 1, 1000), (13, 2, 1000)]
        self.assertFalse(active_progress(rows, {1: (1, 2), 8: (3, 10)}, 4, 7, 14))
        self.assertTrue(active_progress(rows, {1: (1, 2), 7: (3, 12)}, 4, 7, 14))
        with self.assertRaises(ValueError):
            active_progress(rows, {4: (3, 8), 6: (9, 10)}, 4, 7, 14)

    def test_half_open_interval_growth_and_permit(self):
        for row in ((15, 5, 1000), (14, 4, 1000), (14, 5, 0), (14, 5, -1)):
            self.assertFalse(active_progress([(12, 4, 1000), row], {4: (1, 12)}, 4, 5, 15))
        self.assertTrue(active_progress([(12, 4, 1000), (14, 5, 1000)], {4: (1, 12)}, 4, 5, 15))

    def test_every_rank_must_be_ready(self):
        for size in (2, 4):
            rows = [[(7, 3, 1000), (9, 5, 1000)] for _ in range(size)]
            for last_done, expected in ((8, False), (7, True)):
                self.assertEqual(all(active_progress(row, {20+i: (6, last_done if i == size-1 else 7)},
                                                     20+i, 21+i, 10)
                                     for i, row in enumerate(rows)), expected)


if __name__ == "__main__":
    unittest.main()
