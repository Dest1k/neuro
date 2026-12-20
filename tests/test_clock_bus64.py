"""Reproduce the two medians and the paired result from the released sample."""

import csv
import statistics
import unittest
from pathlib import Path


class TestClockBus(unittest.TestCase):
    def test_paired_snapshot(self):
        path = (
            Path(__file__).resolve().parents[1] / "docs/gb202-clock-bus64-20261220.csv"
        )
        with path.open(encoding="utf-8", newline="") as src:
            rows = list(csv.DictReader(src))
        self.assertEqual(len(rows), 16)
        methods = ("unit-list", "bus")
        for i, row in enumerate(rows):
            self.assertEqual(int(row["pair"]), 1 + i // 2)
            self.assertEqual(row["method"], methods[(i // 2 + i) % 2])
            self.assertEqual((row["valid_sources"], row["issue_count"]), ("2", "0"))
            self.assertGreater(int(row["total_ns"]), int(row["other_units_ns"]))
            self.assertGreater(int(row["other_units_ns"]), 0)

        def series(method, key):
            return [int(row[key]) for row in rows if row["method"] == method]

        a, b = [series(m, "total_ns") for m in methods]
        savings = [x - y for x, y in zip(a, b, strict=True)]
        self.assertTrue(all(delta > 0 for delta in savings))
        self.assertEqual(statistics.median(savings), 4_128_750)
        first_methods = [row["method"] for row in rows[::2]]
        by_first = {method: [] for method in methods}
        for first, delta in zip(first_methods, savings, strict=True):
            by_first[first].append(delta)
        self.assertEqual(
            {name: statistics.median(values) for name, values in by_first.items()},
            {"unit-list": 6_419_749, "bus": 1_249_527.5},
        )
        self.assertEqual(
            [statistics.median(series(m, "other_units_ns")) for m in methods],
            [4_936_501, 1_220_111.5],
        )
        self.assertEqual(
            [statistics.median(a), statistics.median(b)], [14_718_096, 10_433_514.5]
        )
