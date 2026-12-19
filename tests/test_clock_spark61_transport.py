"""Offline checks for SPARK61, with no external clock or kernel operations."""

import unittest

from tools.clock_spark61_transport import (
    observer_estimate,
    path_error_s,
    readings,
    replay,
)


class TransportTests(unittest.TestCase):
    def test_measurements(self):
        groups = readings()
        self.assertEqual(list(groups), ["stock", "burst", "spread"])
        for tag, count, upper, fit, maximum in (
            ("stock", 7, 983237639, 136399.235, 0.9853312009),
            ("burst", 11, 987443350, None, None),
            ("spread", 18, 987124944, 79513.449, 0.9891477285),
        ):
            with self.subTest(tag=tag):
                v = replay(groups[tag])
                self.assertEqual(
                    (v["samples"], v["upper_ns"], v["first_fit_ms"]),
                    (count, upper, fit),
                )
                if maximum is None:
                    self.assertIsNone(v["max_estimate_s"])
                else:
                    self.assertAlmostEqual(v["max_estimate_s"], maximum, places=9)

    def test_different_centres(self):
        for sign in (-1, 1):
            self.assertAlmostEqual(
                path_error_s(sign * 0.7, -sign * 0.05, 0.06, 0.001, 0.01, 0.01), 0.906
            )
            self.assertAlmostEqual(
                path_error_s(sign * 0.7, sign * 0.05, 0.06, 0.001, 0.01, 0.01), 0.856
            )

    def test_upper_of_packet_and_source(self):
        self.assertAlmostEqual(path_error_s(0.7, 0, 0.06, 0.001, 0.25, 0.02), 0.876)
        self.assertAlmostEqual(path_error_s(0.7, 0, 0.06, 0.001, 0.01, 0.001), 0.856)

    def test_reject_invalid(self):
        for index, value in (
            (1, float("nan")),
            (2, 0),
            (2, 0.461),
            (3, -0.001),
            (4, float("inf")),
            (5, -0.001),
        ):
            args = [0.7, 0, 0.06, 0.001, 0.01, 0.001]
            args[index] = value
            with self.assertRaises(ValueError):
                path_error_s(*args)

    def test_tampering(self):
        for key in ("spark_pre_ns", "sample", "tx", "hi_ns", "wire_ok", "reserve_ns"):
            rows = readings()["stock"]
            rows[1][key] = "0"
            with self.assertRaises(ValueError):
                replay(rows)
        with self.assertRaises(ValueError):
            replay(readings()["stock"][:-1])

    def test_normal_does_not_imply_fit(self):
        rows = readings()["burst"]
        self.assertIsNone(observer_estimate(rows[0]))
        self.assertGreater(observer_estimate(rows[-1]), 1)
        self.assertIsNone(replay(rows)["first_fit_ms"])
