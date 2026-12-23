# SPDX-License-Identifier: MIT
"""Boundary cases for worker-clock accounting."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from work_split import split


def sample():
    def both(key, left, right, **other):
        return dict(workers={"0": {key: left}, "1": {key: right}}, **other)

    return dict(devices=[0, 1], frames=[dict(start_ns=10), dict(start_ns=81)],
                writer_closed_ns=110, elapsed_ns=100, active_ns={"0": 55, "1": 47},
                phases=[{}, both("first_admitted_ns", 20, 20),
                        both("done_ns", 60, 52, request_in_ns=55, request_end_ns=80),
                        both("first_admitted_ns", 85, 85, frame=1), both("done_ns", 100, 100)])


class Timing(unittest.TestCase):
    def test_outstanding_work_is_not_counted_as_a_pause(self):
        rows = split(sample())
        self.assertEqual(rows["0"], dict(startup=10, active=55, before_demand=0,
                                         service=20, idle_to_grant=1, grant_to_admit=4,
                                         shutdown=10))
        self.assertEqual(rows["1"]["before_demand"], 3)
        self.assertEqual(rows["1"]["service"], 25)
        self.assertTrue(all(sum(row.values()) == 100 for row in rows.values()))

    def test_crossed_phases_and_incomplete_groups(self):
        for update in (dict(elapsed_ns=101), dict(active_ns={"0": 55}),
                       dict(active_ns={"0": 55, "1": 48}), dict(writer_closed_ns=99)):
            with self.assertRaises(ValueError):
                split(dict(sample(), **update))


if __name__ == "__main__":
    unittest.main()
