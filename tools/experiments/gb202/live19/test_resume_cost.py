"""Synthetic offline worker clocks and counts only."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from resume_cost import resume_cost


def fixture():
    before = dict(done_ns=18, ack_tiles=20)
    work = dict(previous_done_ns=18, first_admitted_ns=35, first_done_ns=43,
                first_tiles=60)  # Multiple completions by the first poll.
    after = dict(done_ns=75, ack_tiles=70)
    return dict(phases=[{}, {}, dict(workers={"3": before}, request_end_ns=20),
                        dict(workers={"3": work}, frame=1), dict(workers={"3": after})],
                frames=[{}, dict(start_ns=31)],
                workers={"3": dict(counters=[1, 7, 70])})


class ResumeCost(unittest.TestCase):
    def test_exact_timing_and_work(self):
        cost = resume_cost(fixture(), "3")
        self.assertEqual(cost, dict(settled_to_grant_ns=11, grant_to_admit_ns=4,
                                    first_batch_ns=8, settled_to_first_ns=23,
                                    resumed_batches=5, later_batches=4,
                                    later_tiles=40, later_ns=32))

    def test_single_completion_has_no_following_interval(self):
        row = fixture()
        row["phases"][2]["workers"]["3"]["ack_tiles"] = 60
        row["phases"][4]["workers"]["3"]["done_ns"] = 43
        cost = resume_cost(row, "3")
        self.assertEqual((cost["later_ns"], cost["later_tiles"], cost["later_batches"]),
                         (0, 0, 0))

    def test_clock_and_counter_discontinuities(self):
        for phase, key, value in [(2, "ack_tiles", 21), (2, "ack_tiles", 60),
                                  (3, "previous_done_ns", 17), (3, "first_admitted_ns", 30),
                                  (3, "first_done_ns", True), (4, "done_ns", 43),
                                  (4, "ack_tiles", 80)]:
            row = fixture()
            row["phases"][phase]["workers"]["3"][key] = value
            with self.subTest(phase=phase, key=key), self.assertRaises(ValueError):
                resume_cost(row, "3")


if __name__ == "__main__":
    unittest.main()
