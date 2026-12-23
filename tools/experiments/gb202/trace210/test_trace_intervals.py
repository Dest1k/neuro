"""Synthetic tests for TRACE210. No event records or external dependencies."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import random
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from trace_intervals import trace_intervals

MSK = timezone(timedelta(hours=3))
MONDAY = datetime(2026, 12, 21, tzinfo=MSK)
HOUR = 3600 * 10**9
DAY = 24 * HOUR


def trace(*, start=0, end=20, **options):
    args = dict(origin_msk=MONDAY, coverage=[(start, end)], exclusions={}, requests=[])
    args.update(options)
    return trace_intervals(start, end, **args)


class TraceTests(unittest.TestCase):
    def assert_conservation(self, report):
        for key in ("period_ns", "coverage_ns", "excluded_ns", "missing_ns",
                    "usable_ns", "idle_ns", "busy_ns", "concurrent_ns", "request_ns"):
            self.assertEqual(report["work"][key] + report["rest"][key], report["all"][key])
        for key in ("work", "rest", "all"):
            part = report[key]
            self.assertEqual(part["period_ns"], part["coverage_ns"] + part["missing_ns"])
            self.assertEqual(part["coverage_ns"], part["usable_ns"] + part["excluded_ns"])
            self.assertEqual(part["usable_ns"], part["busy_ns"] + part["idle_ns"])
            self.assertEqual(part["usable_ns"], sum(part["concurrency_ns"].values()))
            self.assertEqual(part["idle_ns"],
                             part["complete"]["time_ns"] + part["censored"]["time_ns"])
            self.assertEqual(part["complete"]["count"],
                             sum(b["count"] for b in part["complete"]["bins"]))

    def test_duplicates_nested_touching_and_half_open_delivery(self):
        requests = [(9, 12), (1, 9), (3, 5), (3, 5), (2, 6), (19, 25), (-4, 0), (20, 22)]
        r = trace(requests=requests)
        self.assertEqual(r["busy"], [(1, 12), (19, 20)])
        self.assertEqual(r["request_count"], 6)
        self.assertEqual(r["concurrency"], [(0, 1, 0), (1, 2, 1), (2, 3, 2),
                                            (3, 5, 4), (5, 6, 2), (6, 12, 1),
                                            (12, 19, 0), (19, 20, 1)])
        self.assertEqual(r["all"]["peak"], 4)
        self.assertEqual(r["all"]["concurrent_ns"], 4)
        self.assertEqual(r["all"]["request_ns"], 20)
        self.assertEqual(r["all"]["complete"]["time_ns"], 7)
        self.assert_conservation(r)

    def test_coverage_holes_and_exclusion_overlap(self):
        r = trace(coverage=[(16, 25), (-1, 4), (3, 8), (8, 12)],
                  exclusions={"maintenance": [(2, 5), (4, 7)], "uncertain": [(6, 17)]},
                  requests=[(1, 19), (7, 17), (9, 11), (20, 21)])
        self.assertEqual(r["coverage"], [(0, 12), (16, 20)])
        self.assertEqual(r["missing"], [(12, 16)])
        self.assertEqual(r["excluded"], [(2, 12), (16, 17)])
        self.assertEqual(r["all"]["excluded_by_category_ns"],
                         {"maintenance": 5, "uncertain": 7})
        self.assertEqual(r["all"]["excluded_ns"], 11)
        self.assertEqual(r["usable"], [(0, 2), (17, 20)])
        self.assertEqual(r["busy"], [(1, 2), (17, 19)])
        self.assertEqual(r["request_count"], 1)
        self.assertEqual(r["all"]["complete"]["count"], 0)
        self.assert_conservation(r)

    def test_cut_gaps_are_censored_once(self):
        r = trace(coverage=[(0, 10), (11, 20)], exclusions={"test": [(4, 6)]},
                  requests=[(1, 3), (12, 14), (17, 18)])
        self.assertEqual([(g["start_ns"], g["end_ns"], g["left_censored"], g["right_censored"])
                          for g in r["gaps"]],
                         [(0, 1, True, False), (3, 4, False, True), (6, 10, True, True),
                          (11, 12, True, False), (14, 17, False, False), (18, 20, False, True)])
        self.assertEqual(r["all"]["censored"],
                         dict(count=5, left_count=3, right_count=3, both_count=1, time_ns=9))
        self.assertEqual(r["all"]["complete"]["p50_ns"], 3)
        self.assert_conservation(r)

    def test_no_observation_vs_empty_observation(self):
        for r in (trace(coverage=[]), trace(exclusions={"unknown": [(-1, 21)]})):
            self.assertEqual(r["usable"], [])
            self.assertEqual(r["gaps"], [])
            self.assertIsNone(r["all"]["peak"])
            self.assertIsNone(r["all"]["complete"]["p95_ns"])
            self.assert_conservation(r)
        r = trace()
        self.assertEqual(r["all"]["peak"], 0)
        self.assertEqual(r["all"]["censored"]["both_count"], 1)
        self.assertEqual(r["all"]["idle_ns"], 20)
        self.assertIsNone(r["all"]["complete"]["p50_ns"])
        self.assert_conservation(r)

    def test_bins_and_nearest_rank_for_complete_gaps(self):
        r = trace(requests=[(0, 1), (2, 3), (5, 6), (9, 10), (18, 19)],
                  bin_edges_ns=(2, 8))
        summary = r["all"]["complete"]
        self.assertEqual([summary[key] for key in ("count", "min_ns", "p50_ns", "p90_ns",
                                                   "p95_ns", "p99_ns", "max_ns")],
                         [4, 1, 2, 8, 8, 8, 8])
        self.assertEqual([(b["lo_ns"], b["hi_ns"], b["count"], b["time_ns"])
                          for b in summary["bins"]], [(0, 2, 1, 1), (2, 8, 2, 5), (8, None, 1, 8)])
        self.assert_conservation(r)

    def test_friday_to_monday_gap_preserves_length(self):
        start = 4 * DAY + 16 * HOUR
        end = 7 * DAY + 11 * HOUR
        r = trace(start=start, end=end, requests=[(0, start + HOUR), (end - HOUR, end)],
                  bin_edges_ns=[3 * HOUR])
        self.assertEqual(len(r["gaps"]), 1)
        g = r["gaps"][0]
        self.assertEqual((g["duration_ns"], g["work_ns"], g["rest_ns"]),
                         (65 * HOUR, 2 * HOUR, 63 * HOUR))
        self.assertEqual(r["work"]["complete"]["p50_ns"], 65 * HOUR)
        self.assertEqual(r["work"]["complete"]["bins"][1]["time_ns"], 2 * HOUR)
        self.assertEqual(r["rest"]["complete"]["bins"][1]["time_ns"], 63 * HOUR)
        self.assertEqual(r["rest"]["complete"]["count"], 0)
        self.assert_conservation(r)

    def test_exact_work_boundaries_and_fractional_origin(self):
        t = MONDAY + timedelta(hours=9, microseconds=-1)
        r = trace(origin_msk=t, end=9 * HOUR + 1001, requests=[(999, 1001),
                  (9 * HOUR + 999, 9 * HOUR + 1001)])
        self.assertEqual(r["work"]["period_ns"], 9 * HOUR)
        self.assertEqual(r["rest"]["period_ns"], 1001)
        self.assertEqual(r["work"]["busy_ns"], 2)
        self.assertEqual(r["rest"]["busy_ns"], 2)
        self.assert_conservation(r)

    def test_large_integer_offsets(self):
        start = 7 * DAY * 10_000
        r = trace(start=start, end=start + 14 * DAY,
                  requests=[(start, start + 1), (start + 2, start + 3)])
        self.assertEqual(r["work"]["period_ns"], 90 * HOUR)
        self.assertEqual(r["all"]["complete"]["time_ns"], 1)
        self.assert_conservation(r)

    def test_invalid_or_unbound_data(self):
        for kw in [dict(start=1, end=1), dict(start=False), dict(end=3.0),
                   dict(origin_msk=MONDAY.replace(tzinfo=None)),
                   dict(origin_msk=MONDAY.astimezone(timezone.utc)), dict(coverage=[(1, 1)]),
                   dict(coverage=[(7, 6)]), dict(requests=[(1, None)]),
                   dict(requests=[(0, 3, 4)]), dict(requests=[(2.0, 3)]),
                   dict(exclusions={"": []}), dict(exclusions={"test": [(False, 1)]}),
                   dict(bin_edges_ns=[1, 1]), dict(bin_edges_ns=[0]), dict(bin_edges_ns=[2, 1])]:
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                trace(**kw)

    def test_random_hourly_reference(self):
        rng = random.Random(210)

        def rows(n):
            return [tuple(t * HOUR for t in sorted(rng.sample(range(-24, 241), 2)))
                    for _ in range(n)]

        def inside(intervals, t):
            return any(a <= t < b for a, b in intervals)

        for _ in range(120):
            coverage = rows(rng.randrange(1, 7))
            reasons = {"maintenance": rows(rng.randrange(3)), "unknown": rows(rng.randrange(3))}
            requests = rows(rng.randrange(10))
            r = trace(end=216 * HOUR, coverage=coverage, exclusions=reasons, requests=requests)
            expected = {"work": {}, "rest": {}}
            for hour in range(216):
                t = hour * HOUR
                valid = inside(coverage, t) and not any(inside(rs, t) for rs in reasons.values())
                self.assertEqual(inside(r["usable"], t), valid)
                if valid:
                    depth = sum(a <= t < b for a, b in requests)
                    self.assertEqual(inside(r["busy"], t), depth > 0)
                    d = MONDAY + timedelta(hours=hour)
                    group = "work" if d.weekday() < 5 and 9 <= d.hour < 18 else "rest"
                    depths = expected[group]
                    depths[depth] = depths.get(depth, 0) + HOUR
            for key, counts in expected.items():
                self.assertEqual(r[key]["concurrency_ns"], counts)
            self.assert_conservation(r)


if __name__ == "__main__":
    unittest.main()
