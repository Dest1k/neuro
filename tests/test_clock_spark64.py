"""Reproduce the timing and count checks from anonymized observations."""

import unittest

from tools.clock_spark64 import evaluate, records


class Measurements(unittest.TestCase):
    def test_paired_costs(self):
        r = evaluate(records())
        self.assertEqual(r["count"], 18)
        self.assertEqual(r["rejected_by_guest"], [9])
        self.assertEqual(r["observer_over_limit"], [])
        self.assertEqual(r["max_estimate_ns"], 995_445_034)
        self.assertEqual(r["cap"]["upper_ns"], 992_434_855)
        self.assertEqual(r["actual"]["upper_ns"], 921_812_944)
        self.assertEqual(r["cap"]["rejected"], [])
        self.assertEqual(r["actual"]["rejected"], [])
        self.assertEqual(r["paired_ns"]["total"], 30_304_241.5)
        self.assertEqual(r["outside_max_sample"], 9)
        self.assertEqual(r["outside_max_ns"], 21_976_950)

    def test_corruption(self):
        for index, key, value in (
            (2, "before_show_pre_ns", "-1"),
            (3, "after_verify_ns", "0"),
            (4, "before_total_ns", "1"),
            (8, "good", "9"),
            (8, "tests", "111-111-1111"),
            (9, "udp_ns", "0"),
            (13, "cap_hi_ns", "980000000"),
            (14, "span_ns", "1"),
            (-1, "after_chronyc_ns", "1"),
        ):
            with self.subTest(key=key):
                rows = records()
                rows[index][key] = value
                with self.assertRaises(ValueError):
                    evaluate(rows)
