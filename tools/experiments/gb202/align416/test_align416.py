# SPDX-License-Identifier: MIT
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "slicetime403"))
from align416 import align_window, analyze_client_window


def pair(before, monotonic, after, *, domain="synthetic"):
    return {
        "boot_before_ns": before,
        "monotonic_ns": monotonic,
        "boot_after_ns": after,
        "domain": domain,
    }


def report(runs):
    return {
        "schema": "reader359.v1",
        "outcome": "deadline",
        "elapsed_ns": 5000,
        "slice_start_ns": 0,
        "packets": len(runs),
        "phases": {"decode": len(runs)},
        "omitted_runs": 0,
        "iteration_gaps": 0,
        "expiries": 0,
        "tail_expired": False,
        "callback_runs": [
            {"phase": "decode", "first_ns": point, "last_ns": point, "count": 1}
            for point in runs
        ],
    }


class Align416Test(unittest.TestCase):
    def test_inner_and_outer_bounds_are_conservative(self):
        result = align_window(
            client_start_ns=6000,
            client_end_ns=6500,
            origin_monotonic_ns=1000,
            before=pair(5000, 4000, 5002),
            after=pair(7000, 6000, 7002),
        )
        self.assertEqual(result["status"], "bounded")
        self.assertEqual(result["outer"],
                         {"start_ns": 3998, "end_ns": 4500})
        self.assertEqual(result["inner"],
                         {"start_ns": 4000, "end_ns": 4498})
        self.assertEqual(result["offset_bounds_ns"],
                         {"lower_ns": 1000, "upper_ns": 1002})

    def test_suspend_step_is_allowed_without_constant_offset(self):
        result = align_window(
            client_start_ns=6000,
            client_end_ns=7500,
            origin_monotonic_ns=1000,
            before=pair(5000, 4000, 5002),
            after=pair(7500, 5500, 7504),
        )
        self.assertEqual(result["status"], "bounded")
        self.assertEqual(result["outer"],
                         {"start_ns": 2996, "end_ns": 5500})
        self.assertEqual(result["inner"],
                         {"start_ns": 4000, "end_ns": 4496})

    def test_offset_regression_preserves_unknown_attribution(self):
        result = align_window(
            client_start_ns=6000,
            client_end_ns=6500,
            origin_monotonic_ns=1000,
            before=pair(5000, 4000, 5002),
            after=pair(6500, 6000, 6900),
        )
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "discontinuity")
        self.assertEqual(result["attribution"], "unknown")

    def test_empty_inner_window_is_not_silently_widened(self):
        result = align_window(
            client_start_ns=6000,
            client_end_ns=6050,
            origin_monotonic_ns=1000,
            before=pair(5000, 4000, 5100),
            after=pair(7000, 6000, 7100),
        )
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "empty-inner")
        self.assertIsNone(result["inner"])
        self.assertEqual(result["outer"],
                         {"start_ns": 3900, "end_ns": 4050})

    def test_bracket_must_cover_client_window(self):
        result = align_window(
            client_start_ns=6000,
            client_end_ns=6500,
            origin_monotonic_ns=1000,
            before=pair(5000, 4000, 6001),
            after=pair(7000, 6000, 7002),
        )
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "bracket")

    def test_domain_mismatch_is_unknown(self):
        result = align_window(
            client_start_ns=6000,
            client_end_ns=6500,
            origin_monotonic_ns=1000,
            before=pair(5000, 4000, 5002, domain="a"),
            after=pair(7000, 6000, 7002, domain="b"),
        )
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "domain")

    def test_capture_origin_is_not_clamped(self):
        result = align_window(
            client_start_ns=6000,
            client_end_ns=6500,
            origin_monotonic_ns=5000,
            before=pair(5000, 4000, 5002),
            after=pair(7000, 6000, 7002),
        )
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "outside-capture")

    def test_negative_upper_offset_is_invalid_evidence(self):
        result = align_window(
            client_start_ns=1000,
            client_end_ns=2000,
            origin_monotonic_ns=0,
            before=pair(100, 1000, 200),
            after=pair(2000, 3000, 2100),
        )
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "offset")
        self.assertEqual(result["attribution"], "unknown")

    def test_monotonic_order_is_required(self):
        result = align_window(
            client_start_ns=7500,
            client_end_ns=8000,
            origin_monotonic_ns=1000,
            before=pair(7000, 7000, 7002),
            after=pair(8000, 6000, 8002),
        )
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "order")

    def test_fully_before_capture_is_empty_not_unknown(self):
        result = align_window(
            client_start_ns=6000,
            client_end_ns=6500,
            origin_monotonic_ns=10000,
            before=pair(5000, 4000, 5002),
            after=pair(7000, 6000, 7002),
        )
        self.assertEqual(result["status"], "empty")
        self.assertEqual(result["attribution"], "none")

    def test_half_open_analysis_keeps_inner_and_outer_distinct(self):
        lines = [
            json.dumps({"event": "bound", "origin_monotonic_ns": 1000}),
            json.dumps(report([3998, 4000, 4500])),
            json.dumps({"event": "end", "state": "HOLD"}),
        ]
        result = analyze_client_window(
            lines,
            client_start_ns=6000,
            client_end_ns=6500,
            origin_monotonic_ns=1000,
            before=pair(5000, 4000, 5002),
            after=pair(7000, 6000, 7002),
        )
        self.assertEqual(result["status"], "bounded")
        self.assertEqual(result["outer_analysis"]["phases"]["decode"]["packets_lo"], 2)
        self.assertEqual(result["inner_analysis"]["phases"]["decode"]["packets_lo"], 1)
        self.assertEqual(result["outer_analysis"]["phases"]["decode"]["envelopes"],
                         [[3998, 3998], [4000, 4000]])


if __name__ == "__main__":
    unittest.main()
