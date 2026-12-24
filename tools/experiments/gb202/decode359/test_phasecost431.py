# SPDX-License-Identifier: MIT
import unittest

from phasecost431 import split


FIELDS = (
    "start_ns",
    "headers_sent_ns",
    "interim_ns",
    "body_ns",
    "sent_ns",
    "content_first_ns",
    "content_last_ns",
    "eof_ns",
    "finish_ns",
)


def _base_report():
    return {
        "start_ns": 100,
        "headers_sent_ns": 200,
        "interim_ns": 300,
        "body_ns": 400,
        "sent_ns": 500,
        "content_first_ns": 600,
        "content_last_ns": 700,
        "eof_ns": 800,
        "finish_ns": 900,
    }


class TestPhaseCost431(unittest.TestCase):
    def test_phases_total_reserve_and_no_field_leak(self):
        report = {
            "start_ns": 1_000_000_000,
            "headers_sent_ns": 1_000_000_100,
            "interim_ns": 1_000_000_250,
            "body_ns": 1_000_000_400,
            "sent_ns": 1_000_000_550,
            "content_first_ns": 1_000_000_700,
            "content_last_ns": 1_000_000_700,
            "eof_ns": 1_000_000_900,
            "finish_ns": 1_000_001_000,
            "ignored_extra": "must not leak",
        }
        stamp = 1_000_000_000
        marker = stamp + 10**10

        result = split(report, stamp_ns=stamp, marker_ns=marker)

        expected = {
            "client_prep_ns": 100,
            "http_to_100_ns": 150,
            "from_100_to_body_ns": 150,
            "send_ns": 150,
            "send_to_content_ns": 150,
            "delivery_ns": 0,
            "to_eof_ns": 200,
            "close_ns": 100,
            "total_ns": 1000,
            "marker_reserve_ns": 9_999_999_450,
        }
        self.assertEqual(result, expected)
        self.assertEqual(set(result), set(expected))
        for field in FIELDS:
            self.assertNotIn(field, result)

    def test_generation_may_cross_marker_after_sending(self):
        report = {
            "start_ns": 2_000,
            "headers_sent_ns": 3_000,
            "interim_ns": 4_000,
            "body_ns": 5_000,
            "sent_ns": 10_000_000_900,
            "content_first_ns": 10_000_001_500,
            "content_last_ns": 10_000_001_600,
            "eof_ns": 10_000_001_700,
            "finish_ns": 10_000_001_800,
        }
        stamp = 1_000
        marker = stamp + 10**10

        result = split(report, stamp_ns=stamp, marker_ns=marker)

        self.assertEqual(result, {
            "client_prep_ns": 1000,
            "http_to_100_ns": 1000,
            "from_100_to_body_ns": 1000,
            "send_ns": 9_999_995_900,
            "send_to_content_ns": 600,
            "delivery_ns": 100,
            "to_eof_ns": 100,
            "close_ns": 100,
            "total_ns": 9_999_999_800,
            "marker_reserve_ns": 100,
        })

    def test_only_content_bounds_may_be_equal(self):
        stamp = 50
        marker = stamp + 10**10

        for left, right in zip(FIELDS, FIELDS[1:]):
            if (left, right) == ("content_first_ns", "content_last_ns"):
                continue
            with self.subTest(left=left, right=right):
                report = _base_report()
                report[right] = report[left]
                with self.assertRaises(ValueError):
                    split(report, stamp_ns=stamp, marker_ns=marker)

        report = _base_report()
        report["content_last_ns"] = report["content_first_ns"]
        result = split(report, stamp_ns=stamp, marker_ns=marker)
        self.assertEqual(result["delivery_ns"], 0)

        report = _base_report()
        report["content_last_ns"] = 599
        with self.assertRaises(ValueError):
            split(report, stamp_ns=stamp, marker_ns=marker)

    def test_stamp_start_and_marker_boundaries(self):
        stamp = 100
        marker = stamp + 10**10
        self.assertEqual(
            split(_base_report(), stamp_ns=stamp, marker_ns=marker)[
                "total_ns"
            ],
            800,
        )

        with self.assertRaises(ValueError):
            split(_base_report(), stamp_ns=101, marker_ns=101 + 10**10)

        with self.assertRaises(ValueError):
            split(_base_report(), stamp_ns=stamp, marker_ns=marker + 1)

        stamp = 1_000
        marker = stamp + 10**10
        report = {
            "start_ns": 2_000,
            "headers_sent_ns": 3_000,
            "interim_ns": 4_000,
            "body_ns": 5_000,
            "sent_ns": marker,
            "content_first_ns": marker + 1,
            "content_last_ns": marker + 2,
            "eof_ns": marker + 3,
            "finish_ns": marker + 4,
        }
        with self.assertRaises(ValueError):
            split(report, stamp_ns=stamp, marker_ns=marker)

        report["sent_ns"] = marker + 1
        report["content_first_ns"] = marker + 2
        report["content_last_ns"] = marker + 3
        report["eof_ns"] = marker + 4
        report["finish_ns"] = marker + 5
        with self.assertRaises(ValueError):
            split(report, stamp_ns=stamp, marker_ns=marker)

    def test_rejects_nonpositive_bool_missing_and_wrong_shape(self):
        stamp = 50
        marker = stamp + 10**10

        with self.assertRaises(ValueError):
            split([], stamp_ns=stamp, marker_ns=marker)

        for name in FIELDS:
            with self.subTest(missing=name):
                report = _base_report()
                del report[name]
                with self.assertRaises(ValueError):
                    split(report, stamp_ns=stamp, marker_ns=marker)

        for name in FIELDS:
            with self.subTest(nonpositive=name):
                report = _base_report()
                report[name] = 0 if name != "finish_ns" else -1
                with self.assertRaises(ValueError):
                    split(report, stamp_ns=stamp, marker_ns=marker)

        for name in FIELDS:
            with self.subTest(bool_field=name):
                report = _base_report()
                report[name] = True
                with self.assertRaises(ValueError):
                    split(report, stamp_ns=stamp, marker_ns=marker)

        with self.assertRaises(ValueError):
            split(_base_report(), stamp_ns=True, marker_ns=10**10 + 1)
        with self.assertRaises(ValueError):
            split(_base_report(), stamp_ns=stamp, marker_ns=True)
        with self.assertRaises(ValueError):
            split(_base_report(), stamp_ns=0, marker_ns=10**10)


if __name__ == "__main__":
    unittest.main()
