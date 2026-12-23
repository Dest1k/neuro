# SPDX-License-Identifier: MIT
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sample_audit import audit, DAY, HOUR, NS


def poll(t, counter=1, active=0, unknown=0, ms=50):
    return [t, ms, t, t, active, 0, unknown, 0, 0, counter, 0, 0, 1, 0, 0, 0, 0]


class Samples(unittest.TestCase):
    def setUp(self):
        self.data = dict(working_days=[[0, DAY]], poll_series_spans=[[0, DAY]],
                         additional_uncertain_intervals=[], poll_max_link_ns=15 * NS,
                         exclusions=dict(unknown=[[0, DAY]], maintenance=[], test=[], outage=[]))

    def test_activity_between_empty_readings(self):
        observations = [poll(0), poll(10 * NS, 2), poll(20 * NS, 2, unknown=1),
                        poll(30 * NS, 2), poll(60 * NS, 2)]
        result = audit(self.data, observations)["polls"]
        self.assertEqual(result["all_zero"], 4)
        self.assertEqual(result["zero_pairs"], 1)
        self.assertEqual(result["hidden_growth"], 1)
        self.assertEqual(result["growth_mask_zero"], 1)

    def test_only_complete_and_same_span(self):
        self.data["poll_series_spans"] = [(0, 2 * NS), (4 * NS, DAY)]
        observations = [poll(0), poll(5 * NS, 2), poll(10 * NS, ms=None),
                        poll(20 * NS, ms=11000), poll(DAY)]
        stats = audit(self.data, observations)["polls"]
        self.assertEqual(stats["polls"], 4)
        self.assertEqual(stats["sampled"], 2)
        self.assertNotIn("zero_pairs", stats)

    def test_cuts_and_local_hours(self):
        self.data["exclusions"]["test"] = [(HOUR + 1, 2 * HOUR)]
        self.data["additional_uncertain_intervals"] = [(5 * HOUR, 6 * HOUR)]
        r = audit(self.data, [poll(h * HOUR, active=2) for h in (1, 5, 6, 9, 18, 22)])
        self.assertEqual(r["after_known_exclusions"]["active_multiple"], 4)
        self.assertEqual([r["sampled_hours"][k]["sampled"]
                          for k in ("office", "shoulder", "night")], [1, 2, 1])

    def test_out_of_order(self):
        with self.assertRaises(ValueError):
            audit(self.data, [poll(0), poll(0)])


if __name__ == "__main__":
    unittest.main()
