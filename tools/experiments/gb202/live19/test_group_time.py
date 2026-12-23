"""Deterministic checks for the parallel response-time split."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from group_time import group_time


def client(*times):
    return dict(zip(("start", "body", "content_first", "content_last", "eof", "finish"),
                    times, strict=True))


class GroupTime(unittest.TestCase):
    def test_crossed_order(self):
        rows = [client(5, 6, 9, 12, 14, 16), client(3, 7, 8, 10, 11, 13)]
        before = [row.copy() for row in rows]
        expected = dict(start_to_body_ns=3, body_to_first_ns=2,
                        first_to_end_ns=8, elapsed_ns=13, body_skew_ns=1)
        self.assertEqual(group_time(rows), expected)
        self.assertEqual(group_time(rows[::-1]), expected)
        self.assertEqual(rows, before)

    def test_ties_and_origin(self):
        for origin in (0, 10**18):
            row = client(*([origin] * 6))
            self.assertEqual(set(group_time([row, row]).values()), {0})

    def test_reject_invalid(self):
        row = client(0, 1, 2, 3, 4, 5)
        for marks in (None, (row, row), [row], [row] * 3, [row, None],
                      [row, {}], [dict(row, stop=8), row]):
            with self.assertRaises(ValueError):
                group_time(marks)
        for key, value in row.items():
            for bad in (value - 2, True, float(value), None):
                with self.assertRaises(ValueError):
                    group_time([row, dict(row, **{key: bad})])


if __name__ == "__main__":
    unittest.main()
