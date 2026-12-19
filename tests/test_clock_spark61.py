"""Synthetic durations only. No real clock, credentials or network."""

import json
import unittest

from tools.clock_spark61 import diagnostic


def sample(x=500_000_000, **changes):
    return {
        "t2_ns": x,
        "t3_ns": x,
        "posted_ns": 1_000_000,
        "rtt_ns": 400_000_000,
        "read_ns": 400_100_000,
        "delay_q16": 0,
        "dispersion_q16": 0,
        "spark_pre_ns": 0,
        "spark_post_ns": 0,
        "wire_ok": True,
    } | changes


class TestSpark61(unittest.TestCase):
    def test_intervals_and_radius(self):
        r = diagnostic(sample())
        self.assertEqual(r["failed_checks"], [])
        self.assertEqual((r["lo_ns"], r["hi_ns"]), (97_000_000, 503_000_001))
        self.assertEqual(r["center_low_ns"], 296_500_000)
        self.assertEqual(r["center_high_ns"], 303_000_001)
        self.assertEqual(r["uncertainty_ns"], 203_000_001)
        self.assertEqual(r["bound_ns"], 503_000_001)
        self.assertNotIn("accepted", r)

    def test_root_upward_rounding_and_no_double_count(self):
        for pre, post, worst in (
            (10_000, 20_000, 22_889),
            (40_000, 20_000, 40_000),
            (20_000, 40_000, 40_000),
            (22_889, 22_889, 22_889),
        ):
            with self.subTest(pre=pre, post=post):
                r = diagnostic(
                    sample(
                        delay_q16=1,
                        dispersion_q16=1,
                        spark_pre_ns=pre,
                        spark_post_ns=post,
                    )
                )
                self.assertEqual(r["packet_root_ns"], 22_889)
                self.assertEqual(r["reserve_ns"], 3_000_000 + worst)

    def test_signed_edges_and_one_ns_overflow(self):
        for x, direction, key in (
            (996_999_999, 1, "upper_ok"),
            (-597_000_000, -1, "lower_ok"),
        ):
            r = diagnostic(sample(x))
            self.assertEqual(r["failed_checks"], [])
            self.assertEqual(r["bound_ns"], 1_000_000_000)
            r = diagnostic(sample(x + direction))
            self.assertEqual(r["failed_checks"], [key])
            self.assertEqual(r["bound_ns"], 1_000_000_001)

    def test_unknown_sign_including_contact_with_zero(self):
        for x in (-3_000_001, 200_000_000, 403_000_000):
            self.assertEqual(diagnostic(sample(x))["failed_checks"], ["sign_known"])

    def test_kernel_rtt_and_age_edges(self):
        row = sample(rtt_ns=460_000_000, read_ns=1_299_999_999)
        r = diagnostic(row)
        self.assertEqual(r["failed_checks"], [])
        self.assertEqual(r["lo_ns"], 37_000_000)
        row.update(rtt_ns=460_000_001, read_ns=1_300_000_000, spark_post_ns=500_000_000)
        r = diagnostic(row)
        self.assertCountEqual(
            r["failed_checks"], ["read_age", "rtt", "upper_ok", "sign_known"]
        )
        self.assertEqual(r["hi_ns"], 1_003_000_001)

    def test_nested_center_requires_posted_span(self):
        r = diagnostic(sample(t3_ns=899_000_001))
        self.assertEqual(r["failed_checks"], ["lo_le_c"])
        self.assertEqual(r["server_span_ns"], 399_000_001)
        self.assertIsNotNone(r["lo_ns"])

    def test_invalid_source_or_order_retains_failures_without_bounds(self):
        for bad, failed in (
            ({"wire_ok": 1}, "wire_ok"),
            ({"wire_ok": False}, "wire_ok"),
            ({"spark_pre_ns": -1}, "spark_pre"),
            ({"spark_post_ns": -1}, "spark_post"),
            ({"posted_ns": 400_000_000}, "receive_order"),
            ({"read_ns": 399_999_999}, "receive_order"),
            ({"t3_ns": 499_999_999}, "remote_span"),
            ({"t3_ns": 900_000_001}, "remote_span"),
            ({"delay_q16": -1}, "delay"),
            ({"dispersion_q16": 2**32}, "dispersion"),
        ):
            with self.subTest(bad=bad):
                r = diagnostic(sample(**bad))
                self.assertIn(failed, r["failed_checks"])
                self.assertIsNone(r["reserve_ns"])
                self.assertIsNone(r["bound_ns"])

    def test_multiple_failures_and_root_limit(self):
        r = diagnostic(sample(dispersion_q16=65536))
        self.assertCountEqual(
            r["failed_checks"], ["root_distance", "upper_ok", "sign_known"]
        )
        r = diagnostic(sample(wire_ok=False, spark_post_ns=-1, read_ns=1_300_000_000))
        self.assertCountEqual(r["failed_checks"], ["wire_ok", "spark_post", "read_age"])
        self.assertIsNone(r["hi_ns"])

    def test_bad_input_never_echoed(self):
        row = sample(delay_q16=True, t3_ns=0.5, unexpected="private")
        del row["spark_pre_ns"]
        r = diagnostic(row)
        self.assertCountEqual(
            r["failed_checks"], ["schema", "delay_q16", "t3_ns", "spark_pre_ns"]
        )
        self.assertIsNone(r["lo_ns"])
        self.assertNotIn("private", json.dumps(r))
        self.assertNotIn("unexpected", json.dumps(r))
        self.assertEqual(diagnostic(None)["failed_checks"], ["schema"])
