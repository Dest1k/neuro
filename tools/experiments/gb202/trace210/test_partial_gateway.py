"""Synthetic tests for the timestamp-free partial gateway summary."""
from pathlib import Path
import random
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from partial_gateway import idle_ranges, partial_gateway


def window(rows, observations=(), margin=0):
    return dict(gateway_samples=rows, freeze_observations=observations,
                clock_shift_margin_ns=margin)


class PartialGatewayTests(unittest.TestCase):
    def test_idle_endpoints_can_hide_completed_work(self):
        rows = [(0, 0, 0, 0), (1, 0, 0, 0), (5, 0, 0, 0), (6, 0, 2, 2),
                (9, 0, 2, 2), (10, 1, 3, 2), (16, 0, 3, 3), (18, 0, 3, 3)]
        self.assertEqual(idle_ranges(rows), [(0, 5), (6, 9), (16, 18)])
        r = partial_gateway([window(rows)])
        self.assertEqual((r["gateway_span_ns"], r["idle_ns"]), (18, 10))
        self.assertEqual(r["idle_lengths_ns"], [2, 3, 5])
        self.assertEqual(r["no_bracket_ns"], 10)

    def test_rebased_and_outstanding(self):
        # A request arrived before observation. Equal counter deltas alone
        # are insufficient, including when both counters remain zero.
        rows = [(1, 1, 0, 0), (4, 1, 0, 0), (6, 2, 1, 0), (9, 1, 1, 1),
                (11, 0, 1, 2), (15, 0, 1, 2)]
        self.assertEqual(idle_ranges(rows), [(11, 15)])
        r = partial_gateway([window(rows)])
        self.assertEqual((r["busy_proven_ns"], r["ambiguous_ns"], r["idle_upper_ns"]),
                         (8, 2, 6))
        self.assertEqual((r["admitted_delta"], r["completed_delta"]), (1, 2))
        self.assertEqual(r["peak_active"], 2)

    def test_partial_turnover_proves_busy_but_full_turnover_does_not(self):
        rows = [(0, 3, 10, 7), (4, 3, 12, 9), (12, 3, 15, 12), (15, 3, 15, 12)]
        r = partial_gateway([window(rows)])
        self.assertEqual(r["busy_proven_ns"], 7)
        self.assertEqual(r["ambiguous_ns"], 8)
        self.assertEqual((r["idle_ns"], r["idle_upper_ns"]), (0, 8))
        self.assertEqual((r["admitted_delta"], r["completed_delta"]), (5, 5))

    def test_counter_deltas_skip_between_window_changes(self):
        w1 = window([(0, 2, 50, 48), (4, 1, 50, 49)])
        w2 = window([(20, 0, 0, 0), (22, 0, 0, 0), (24, 4, 4, 0)])
        r = partial_gateway([w2, w1])
        self.assertEqual((r["admitted_delta"], r["completed_delta"]), (4, 1))
        self.assertEqual((r["gateway_span_ns"], r["peak_active"]), (8, 4))
        self.assertEqual((r["idle_ns"], r["idle_upper_ns"]), (2, 4))
        self.assertEqual((r["busy_proven_ns"], r["ambiguous_ns"]), (4, 2))

    def test_bracket_widths_and_mixed_flags(self):
        rows = [(2, 0, 0, 0), (12, 0, 0, 0)]
        obs = [(0, 2, 1, 1), (2, 3, 0, 1), (4, 8, 0, 0), (8, 10, 1, 1),
               (10, 16, 1, 1), (16, 17, 1, 0)]
        r = partial_gateway([window(rows, obs)])
        b = r["brackets"]
        self.assertEqual(b["frozen"], dict(observations=3, intersecting=2, overlap_ns=4,
                                            contained=1, contained_width_ns=2))
        self.assertEqual(b["clear"]["overlap_ns"], 4)
        self.assertEqual(b["mixed"]["overlap_ns"], 1)
        self.assertEqual(r["no_bracket_ns"], 1)

    def test_one_bracket_two_ranges(self):
        rows = [(0, 0, 0, 0), (3, 0, 0, 0), (6, 0, 1, 1), (10, 0, 1, 1)]
        r = partial_gateway([window(rows, [(1, 8, 1, 1)])])
        b = r["brackets"]["frozen"]
        self.assertEqual((b["intersecting"], b["contained"], b["overlap_ns"]), (1, 0, 4))
        self.assertEqual(r["no_bracket_ns"], 3)

    def test_optional_edge_guard_preserves_gateway_totals(self):
        rows = [(1, 0, 0, 0), (11, 0, 0, 0), (12, 0, 1, 1), (14, 0, 1, 1)]
        w = window(rows, [(0, 3, 1, 1), (3, 9, 0, 0), (12, 14, 1, 1)], margin=2)
        nominal = partial_gateway([w])
        guarded = partial_gateway([w], guard_edges=True)
        self.assertEqual(nominal["idle_ns"], guarded["idle_ns"])
        self.assertEqual((nominal["comparison_ns"], guarded["comparison_ns"]), (12, 6))
        self.assertEqual(nominal["brackets"]["frozen"]["overlap_ns"], 4)
        self.assertEqual(guarded["brackets"]["frozen"]["intersecting"], 0)

    def test_independent_windows_no_order_pairing_or_timestamp_leak(self):
        def series(t):
            return window([(t, 0, 0, 0), (t + 8, 0, 0, 0)], [(t + 2, t + 5, 1, 1)])

        expected = partial_gateway([series(0), series(8)])
        self.assertEqual(expected["idle_ranges"], 2)
        self.assertEqual(expected["gateway_span_ns"], 16)
        self.assertEqual(partial_gateway([series(10**18), series(30)]), expected)
        with self.assertRaises(ValueError):
            partial_gateway([series(0), series(7)])

    def test_no_intervals_from_empty_and_single_read(self):
        for rows in ([], [(1, 0, 0, 0)]):
            r = partial_gateway([window(rows, [(0, 3, 1, 1)])])
            self.assertEqual(r["idle_ns"], 0)
            self.assertEqual((r["idle_upper_ns"], r["busy_proven_ns"]), (0, 0))
            self.assertEqual(r["peak_active"], 0 if rows else None)
            self.assertEqual(r["brackets"]["frozen"]["intersecting"], 0)

    def test_corrupt_rows_are_not_idle(self):
        for bad in [(0, 0, 1, 1), (2, 0, 0, 0), (2, 0, 1, 2), (2, -1, 1, 2),
                    (2, 0, 2), (2, 0, False, 2), (2, 1.0, 2, 1)]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                idle_ranges([(0, 0, 1, 1), bad])
        valid = [(1, 0, 0, 0), (9, 0, 0, 0)]
        for bad in [(5, 5, 0, 0), (4, 8, 1, 1), (6, 7, 0, 2), (5, 6, True, 0)]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                partial_gateway([window(valid, [(0, 5, 0, 0), bad])])
        for bad in [-1, True, 1.5]:
            with self.assertRaises(ValueError):
                partial_gateway([window(valid, margin=bad)], guard_edges=True)

    def test_discrete_reference(self):
        rng = random.Random(210)
        for _ in range(100):
            busy = {t for t in range(50) if rng.random() < 0.3}
            # Each selected tick carries a separate request. Poll only at
            # even ticks, so some requests start and finish between reads.
            rows = [(t, int(t in busy), sum(s <= t for s in busy), sum(s < t for s in busy))
                    for t in range(0, 51, 2)]
            idle = {s for t in range(0, 50, 2) if busy.isdisjoint([t, t + 1, t + 2])
                    for s in (t, t + 1)}
            obs = [(t, t + 3, 1, 1) for t in range(0, 50, 5)]
            r = partial_gateway([window(rows, obs)])
            self.assertEqual(r["idle_ns"], len(idle))
            self.assertEqual(r["brackets"]["frozen"]["overlap_ns"],
                             sum(s % 5 < 3 for s in idle))

    def test_busy_and_idle_bounds_cover_real_concurrent_requests(self):
        rng = random.Random(211)
        for _ in range(100):
            requests = [tuple(sorted(rng.sample(range(-5, 36), 2)))
                        for _ in range(rng.randrange(12))]
            rows = [(t, sum(a <= t < b for a, b in requests),
                     sum(a <= t for a, b in requests), sum(b <= t for a, b in requests))
                    for t in range(0, 31, 5)]
            actual_idle = sum(not any(a <= t < b for a, b in requests) for t in range(30))
            r = partial_gateway([window(rows)])
            self.assertLessEqual(r["idle_ns"], actual_idle)
            self.assertLessEqual(actual_idle, r["idle_upper_ns"])
            self.assertEqual(r["idle_ns"] + r["ambiguous_ns"] + r["busy_proven_ns"], 30)
            self.assertEqual(r["admitted_delta"], sum(0 < a <= 30 for a, b in requests))
            self.assertEqual(r["completed_delta"], sum(0 < b <= 30 for a, b in requests))


if __name__ == "__main__":
    unittest.main()
