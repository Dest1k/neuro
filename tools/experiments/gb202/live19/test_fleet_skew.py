"""Synthetic records and two replayed B33 card summaries. No device I/O."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fleet_skew import fleet_skew


def row(ack, read, grant, delay):
    return dict(to_ack_ns=ack, to_read_ns=read, first=dict(
        settled_to_grant=grant, grant_to_first=delay, settled_to_first=grant + delay))


class FleetSkew(unittest.TestCase):
    def test_b33(self):
        rows = {"0": row([405664, 3164656], [845406, 3244992], 176101040, 28440069),
                "1": row([826288, 2589463], [1165764, 2795968], 176101040, 22566921)}
        before = deepcopy(rows)
        self.assertEqual(fleet_skew(rows), dict(
            ack_span=(420624, 575193), read_span=(320358, 449024),
            all_read=(1165764, 3244992), resume_span=5873148, all_resumed=204541109))
        self.assertEqual(rows, before)

    def test_one_and_four(self):
        data = {str(i): row((i,) * 8, (10 + 2*i,) * 8, 0, 3-i) for i in reversed(range(4))}
        self.assertEqual(fleet_skew({"0": data["0"]})["ack_span"], (0,) * 8)
        self.assertEqual(fleet_skew(data), dict(
            ack_span=(3,) * 8, read_span=(6,) * 8, all_read=(16,) * 8,
            resume_span=3, all_resumed=3))

    def test_reject(self):
        good = row([1], [2], 1, 3)
        for bad in (None, {}, row([], [], 1, 3), row([1, 2], [1, 2], 1, 3),
                    row([2], [1], 1, 3), row([1], [2], 2, 3), row([True], [2], 1, 3),
                    row([1], [2], 1, -1), row([1], [2], 1, 3.0),
                    dict(good, first=dict(good["first"], settled_to_first=77))):
            with self.assertRaises(ValueError):
                fleet_skew({"0": good, "1": bad})
        for bad in ({}, {"1": good}, {0: good}, {"0": good, "1": good, "2": good}):
            with self.assertRaises(ValueError):
                fleet_skew(bad)


if __name__ == "__main__":
    unittest.main()
