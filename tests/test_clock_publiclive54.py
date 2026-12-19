"""Public timing CSV replay and rejection of internally inconsistent data."""

import unittest

from tools.clock_publiclive54 import analyze, bounds, read_pair


def shifted(row, delta):
    """Shift the source clock only, preserving every interval and duration."""
    keys = ("t2_minus_t1_ns", "lo_ns", "center_low_ns", "center_high_ns", "hi_ns")
    return (
        row
        | {k: row[k] + delta for k in keys}
        | {"upper_margin_ns": row["upper_margin_ns"] - delta}
    )


class PublicLive54(unittest.TestCase):
    def setUp(self):
        self.a, self.b = read_pair()

    def test_real_pair_and_sensitivity(self):
        result = analyze([self.a, self.b])
        self.assertEqual(result["overlap_ns"], 214_311_595)
        a, b = result["observations"]
        self.assertEqual((a["lo_ns"], a["hi_ns"]), (641_162_278, 987_474_574))
        self.assertEqual((b["lo_ns"], b["hi_ns"]), (687_917_962, 902_229_557))
        self.assertEqual(
            (a["tcp_to_connect_ns"], b["tcp_to_connect_ns"]), (137_076_229, 232_595_600)
        )
        self.assertEqual(
            (a["hypothetical_hi_from_prep_ns"], b["hypothetical_hi_from_prep_ns"]),
            (1_125_348_594, 1_135_466_315),
        )
        self.assertEqual(
            (a["full_to_kernel_ns"], b["full_to_kernel_ns"]), (470_472_944, 433_869_166)
        )

    def test_pair_chronology(self):
        for rows in (
            [self.a],
            [self.b, self.a],
            [self.a, self.a],
            [self.a, self.b, self.a],
        ):
            with self.assertRaises(ValueError):
                analyze(rows)
        for field in ("overlap_ns", "post_read_gap_ns", "pair_accepted"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                analyze([self.a, self.b | {field: 0}])
        bad = self.a.copy()
        del bad["bridge_frame_begin_ns"]
        with self.assertRaises(ValueError):
            analyze([bad, self.b])

    def test_strict_deadlines_and_reversed_marks(self):
        for field, value in {
            "bridge_connect_ready_ns": self.a["bridge_frame_begin_ns"] + 1,
            "first_begin_ticks": self.a["first_end_ticks"] + 1,
            "closed_ticks": 12_000_000,
            "before_send_ns": 1_290_000_000,
            "spent_ns": 740_000_000,
            "prep_ns": 740_000_000,
            "rx_queue_ns": -1,
            "ready_kernel_ns": self.a["ready_ns"] + 1,
            "read_boot_gap_ns": 1_000_000,
            "posted_wall_gap_ns": -3_000_000,
        }.items():
            with self.subTest(field=field), self.assertRaises(ValueError):
                analyze([self.a | {field: value}, self.b])

    def test_bad_values_despite_green_flags(self):
        for field in (
            "center_low_ns",
            "center_high_ns",
            "reserve_ns",
            "slack_ns",
            "age_ns",
            "root_delay_q16",
            "server_span_ns",
            "upper_margin_ns",
            "uncertainty_ns",
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                analyze([self.a | {field: self.a[field] + 1}, self.b])
        with self.assertRaisesRegex(ValueError, "RTT"):
            bounds(
                self.a
                | {
                    "rtt_ns": 460_000_001,
                    "sample_ns": 460_000_010,
                    "age_ns": 460_000_010 - self.a["read_wall_gap_ns"],
                }
            )
        with self.assertRaisesRegex(ValueError, "age"):
            bounds(
                self.a
                | {
                    "age_ns": 1_250_000_000,
                    "sample_ns": 1_250_000_000 + self.a["read_wall_gap_ns"],
                }
            )

    def test_inclusive_offset_and_strict_overlap(self):
        delta = self.a["upper_margin_ns"]
        self.assertEqual(bounds(shifted(self.a, delta))[1], 1_000_000_000)
        with self.assertRaisesRegex(ValueError, "offset"):
            bounds(shifted(self.a, delta + 1))
        for width in (1, 0, -1):
            b = shifted(self.b, self.a["lo_ns"] + width - self.b["hi_ns"])
            b["overlap_ns"] = width
            if width > 0:
                self.assertEqual(analyze([self.a, b])["overlap_ns"], width)
            else:
                with self.assertRaisesRegex(ValueError, "pair"):
                    analyze([self.a, b])
