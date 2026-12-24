# SPDX-License-Identifier: MIT
import json
import unittest

from slicetime403 import analyze_lines


def report(elapsed, runs, *, outcome="deadline", omitted=0, gaps=0,
           expiries=0, tail=False, slice_start=None, packets=None, phases=None):
    phase_counts = {}
    for phase, _first, _last, count in runs:
        phase_counts[phase] = phase_counts.get(phase, 0) + count
    packet_count = sum(phase_counts.values())
    if omitted:
        packet_count += 1
        phase_counts["decode"] = phase_counts.get("decode", 0) + 1
    return {
        "schema": "reader359.v1",
        "outcome": outcome,
        "elapsed_ns": elapsed,
        "slice_start_ns": elapsed if slice_start is None else slice_start,
        "packets": packet_count if packets is None else packets,
        "phases": phase_counts if phases is None else phases,
        "omitted_runs": omitted,
        "iteration_gaps": gaps,
        "expiries": expiries,
        "tail_expired": tail,
        "callback_runs": [
            {"phase": phase, "first_ns": first, "last_ns": last, "count": count}
            for phase, first, last, count in runs
        ],
    }


def analyze(reports, start, end, *, terminal=True):
    lines = [json.dumps({"event": "bound", "origin_monotonic_ns": 0})]
    lines.extend(json.dumps(report) for report in reports)
    if terminal:
        lines.append(json.dumps({"event": "end", "state": "HOLD"}))
    return analyze_lines(lines, start, end)


class SliceTime403Test(unittest.TestCase):
    def test_positive_slice_excludes_warmup_and_accumulates_independent_runs(self):
        first = report(300, [
            ("decode", 50, 75, 2),
            ("prefill", 100, 150, 2),
            ("decode", 200, 250, 2),
        ], slice_start=0)
        second = report(500, [
            ("decode", 300, 350, 2),
            ("mixed", 400, 450, 2),
        ], slice_start=301)
        result = analyze([first, second], 100, 500)
        self.assertEqual(result["outcome"], "exact")
        self.assertTrue(result["complete"])
        self.assertEqual(result["phases"]["decode"]["packets_lo"], 4)
        self.assertEqual(result["phases"]["decode"]["packets_hi"], 4)
        self.assertEqual(result["phases"]["decode"]["envelope_ns"], 100)
        self.assertEqual(result["phases"]["prefill"]["packets_lo"], 2)
        self.assertEqual(result["phases"]["mixed"]["packets_lo"], 2)
        self.assertNotIn(50, result["phases"]["decode"]["envelopes"])

    def test_single_packet_cannot_span_two_timestamps(self):
        source = report(500, [("decode", 300, 350, 1)], slice_start=0)
        with self.assertRaises(ValueError):
            analyze([source], 100, 500)

    def test_retained_counts_must_match_each_declared_phase(self):
        source = report(500, [("decode", 300, 350, 2)], slice_start=0,
                        packets=2, phases={"prefill": 2})
        with self.assertRaises(ValueError):
            analyze([source], 100, 500)

    def test_every_omitted_run_needs_at_least_one_missing_packet(self):
        source = report(500, [("decode", 300, 350, 2)], omitted=2,
                        slice_start=0)
        with self.assertRaises(ValueError):
            analyze([source], 100, 500)

    def test_left_and_right_boundary_counts_are_bounds(self):
        source = report(500, [
            ("prefill", 100, 150, 2),
            ("decode", 200, 350, 3),
        ], slice_start=0)
        result = analyze([source], 150, 300)
        self.assertEqual(result["outcome"], "bounded")
        self.assertEqual(result["phases"]["prefill"]["packets_lo"], 1)
        self.assertEqual(result["phases"]["prefill"]["packets_hi"], 1)
        self.assertEqual(result["phases"]["prefill"]["envelope_ns"], 0)
        self.assertEqual(result["phases"]["decode"]["packets_lo"], 1)
        self.assertEqual(result["phases"]["decode"]["packets_hi"], 2)
        self.assertEqual(result["phases"]["decode"]["envelope_ns"], 100)

    def test_spanning_run_has_zero_known_packets_inside(self):
        source = report(500, [("decode", 200, 350, 3)], slice_start=0)
        result = analyze([source], 225, 275)
        self.assertEqual(result["phases"]["decode"]["packets_lo"], 0)
        self.assertEqual(result["phases"]["decode"]["packets_hi"], 1)
        self.assertEqual(result["phases"]["decode"]["envelope_ns"], 50)

    def test_two_endpoint_only_spanning_run_has_no_possible_packet(self):
        source = report(500, [("decode", 200, 350, 2)], slice_start=0)
        result = analyze([source], 225, 275)
        self.assertEqual(result["outcome"], "no_data")
        self.assertEqual(result["phases"], {})

    def test_stop_without_normal_end_is_incomplete(self):
        source = report(500, [("decode", 200, 350, 3)], outcome="stop",
                        slice_start=0)
        result = analyze([source], 100, 400, terminal=False)
        self.assertEqual(result["outcome"], "incomplete")
        self.assertFalse(result["complete"])
        self.assertIn("outcome", result["unknown"])

    def test_stale_or_expiry_marks_coverage_incomplete(self):
        for changes in ({"outcome": "stale"}, {"expiries": 1},
                        {"tail": True}, {"gaps": 1}):
            with self.subTest(changes=changes):
                source = report(500, [("decode", 200, 350, 3)],
                                slice_start=0, **changes)
                result = analyze([source], 100, 400)
                self.assertEqual(result["outcome"], "incomplete")
                self.assertFalse(result["complete"])
                self.assertEqual(result["phases"]["decode"]["packets_hi"], 3)

    def test_omitted_history_is_not_silently_filled(self):
        first = report(200, [
            ("decode", 50, 50, 1),
            ("prefill", 100, 100, 1),
        ], slice_start=0)
        second = report(300, [
            ("prefill", 100, 150, 2),
            ("decode", 200, 200, 1),
        ], omitted=1, slice_start=201)
        result = analyze([first, second], 0, 300)
        self.assertEqual(result["outcome"], "incomplete")
        self.assertEqual(result["phases"]["prefill"]["packets_lo"], 3)
        self.assertEqual(result["phases"]["decode"]["packets_lo"], 2)
        self.assertIn("history", result["unknown"])

    def test_same_position_in_two_slices_is_not_a_global_identity(self):
        first = report(200, [("decode", 50, 50, 1)], slice_start=0)
        second = report(300, [("prefill", 50, 60, 2)], slice_start=201)
        result = analyze([first, second], 0, 300)
        self.assertEqual(result["outcome"], "exact")
        self.assertEqual(result["phases"]["decode"]["packets_lo"], 1)
        self.assertEqual(result["phases"]["prefill"]["packets_lo"], 2)

    def test_missing_end_marks_normal_capture_truncated(self):
        source = report(200, [("decode", 50, 50, 1)], slice_start=0)
        result = analyze([source], 0, 300, terminal=False)
        self.assertEqual(result["outcome"], "incomplete")
        self.assertIn("truncated", result["unknown"])

    def test_packet_phase_mismatch_is_rejected(self):
        source = report(200, [("decode", 50, 50, 1)], slice_start=0,
                        packets=2, phases={"prefill": 1})
        with self.assertRaises(ValueError):
            analyze([source], 0, 300)

    def test_records_after_end_are_rejected(self):
        source = report(200, [("decode", 50, 50, 1)], slice_start=0)
        lines = [json.dumps({"event": "bound", "origin_monotonic_ns": 0}),
                 json.dumps({"event": "end", "state": "HOLD"}),
                 json.dumps(source)]
        with self.assertRaises(ValueError):
            analyze_lines(lines, 0, 300)

    def test_partial_json_line_is_rejected(self):
        lines = [json.dumps({"event": "bound", "origin_monotonic_ns": 0}),
                 '{"schema":"reader359.v1"']
        with self.assertRaises(ValueError):
            analyze_lines(lines, 0, 100)

    def test_empty_slice_is_no_data_not_zero_activity(self):
        source = report(100, [("decode", 50, 75, 2)], slice_start=0)
        result = analyze([source], 200, 300)
        self.assertEqual(result["outcome"], "no_data")
        self.assertEqual(result["phases"], {})


if __name__ == "__main__":
    unittest.main()
