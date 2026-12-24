"""Synthetic release observations. No inference calls."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from stream_cadence import Release, describe


class CadenceTests(unittest.TestCase):
    def measure(self, events, **kwargs):
        config = dict(attempt="a", source="engine_groups", start_ns=0, end_ns=300,
                      expected_events=len(events), expected_amount=64, stall_ns=15)
        return describe(events, **{**config, **kwargs})

    def test_grouped_does_not_invent_token_times(self):
        for sizes in ([1] + [6]*10 + [3], [1, 5] + [6]*9 + [4]):
            events = [Release("a", i, (i+1)*10, size) for i, size in enumerate(sizes)]
            result = self.measure(events)
            self.assertEqual(result["gaps_ns"], [10]*11)
            self.assertEqual(result["release_sizes"], sizes)
            self.assertNotIn("server_itl_ms", result)
            self.assertNotIn("qualified", result)

    def test_visible_stall_across_empty_events(self):
        result = self.measure([Release("a", 0, 5, 0), Release("a", 1, 30, 2),
                               Release("a", 2, 45, 0), Release("a", 3, 80, 62)],
                              source="visible_text")
        self.assertEqual(result["unit"], "characters")
        self.assertEqual(result["time_to_first_ns"], 30)
        self.assertEqual(result["tail_ns"], 220)
        self.assertEqual(result["p99_ns"], 50)
        self.assertEqual(result["stalls"], 1)
        self.assertEqual(result["excess_fraction"], .7)

    def test_missing_or_mixed_data_rejected(self):
        start = Release("a", 0, 10, 1)
        for last in (Release("b", 1, 40, 63), Release("a", 2, 20, 63),
                     Release("a", 1, 5, 63), Release("a", 1, 20, 62),
                     Release("a", True, 20, 63)):
            with self.assertRaises(ValueError):
                self.measure([start, last])
        with self.assertRaises(ValueError):
            self.measure([Release("a", 0, 10, 64)], expected_events=2)

    def test_prefix_deficit_and_full_stalls_expose_grouping(self):
        uniform = self.measure(
            [Release("a", i, i + 1, 1) for i in range(4)],
            end_ns=4, expected_amount=4,
        )
        burst = self.measure(
            [Release("a", 0, 4, 4)], end_ns=4, expected_amount=4,
            source="usage_tokens",
        )
        self.assertEqual(uniform["prefix_deficit_amount_ns"], 10)
        self.assertEqual(burst["prefix_deficit_amount_ns"], 16)
        self.assertEqual(uniform["prefix_deficit_fraction"], .625)
        self.assertEqual(burst["prefix_deficit_fraction"], 1)
        self.assertEqual(uniform["max_stall_ns"], 1)
        self.assertEqual(burst["max_stall_ns"], 4)
        self.assertNotIn("server_itl_ms", uniform)

    def test_usage_tokens_are_deltas_not_raw_cumulative_counts(self):
        raw = [Release("a", 0, 1, 1), Release("a", 1, 2, 3)]
        with self.assertRaises(ValueError):
            self.measure(raw, end_ns=2, expected_amount=3, source="usage_tokens")
        deltas = [Release("a", 0, 1, 1), Release("a", 1, 2, 2)]
        result = self.measure(deltas, end_ns=2, expected_amount=3, source="usage_tokens")
        self.assertEqual(result["prefix_deficit_amount_ns"], 5)

    def test_prefix_deficit_matches_discrete_integral_with_nonzero_start(self):
        result = self.measure(
            [Release("a", 0, 20, 0), Release("a", 1, 30, 2),
             Release("a", 2, 50, 0), Release("a", 3, 70, 2)],
            start_ns=10, end_ns=90, expected_amount=4,
        )
        direct = 20 * 4 + 40 * 2 + 20 * 0
        self.assertEqual(result["prefix_deficit_amount_ns"], direct)
        self.assertEqual(result["prefix_deficit_fraction"], .5)
        self.assertEqual(result["max_stall_ns"], 40)

    def test_single_event_has_no_p99(self):
        result = self.measure([Release("a", 0, 20, 64)])
        self.assertIsNone(result["p99_ns"])
        self.assertIsNone(result["excess_fraction"])
