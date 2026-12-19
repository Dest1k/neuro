"""Private endpoints and services are unnecessary for the SPARK63 replay."""

import unittest

from tools.clock_spark63 import records, replay


class Spark63Tests(unittest.TestCase):
    def test_reject_bad_evidence(self):
        for index, field, value in (
            (0, "wire_ok", "False"),
            (0, "independent", "1"),
            (0, "spark_pre_ns", "0"),
            (0, "spark_post_ns", "125000001"),
            (0, "span_ns", "600000000"),
            (0, "actual_lo_ns", "0"),
            (0, "cap_hi_ns", "0"),
            (1, "good", "1"),
            (0, "span_ns", "100000000"),
            (0, "skew_ppm", "inf"),
            (1, "track_age_ms", "nan"),
            (1, "sample", "1"),
            (-1, "rtt_ns", "1"),
            (-1, "wire_ok", "True"),
            (-1, "span_ns", "2"),
            (-1, "independent", "2"),
            (-1, "actual_hi_ns", "0"),
            (-1, "cap_failure", "upper_ok"),
            (-1, "kind", "sample"),
        ):
            with self.subTest(field=field):
                rows = records()
                rows[index][field] = value
                with self.assertRaises(ValueError):
                    replay(rows)

    def test_complete_series(self):
        result = replay(records())
        self.assertEqual(result["count"], 18)
        self.assertEqual(result["rejected_by_guest"], [9])
        self.assertEqual(result["observer_over_limit"], [15, 16])
        self.assertEqual(result["max_estimate_ns"], 1_002_700_721)
        self.assertEqual(result["first_fit_ms"], 77_478.879)
        self.assertEqual(result["actual"]["upper_ns"], 927_955_881)
        self.assertEqual(result["actual"]["rejected"], [])
        self.assertEqual(result["cap"]["upper_ns"], 1_005_359_588)
        self.assertEqual(result["cap"]["rejected"], [9])

    def test_no_silent_promotion(self):
        for index, field, value in (
            (8, "good", "9"),
            (8, "tests", "111-111-1111"),
            (8, "cap_failure", ""),
            (14, "estimate_ns", "999999999"),
            (-1, "good", "18"),
        ):
            with self.subTest(field=field):
                rows = records()
                rows[index][field] = value
                with self.assertRaises(ValueError):
                    replay(rows)
