"""Simulated BOOTTIME only. No clients or engine."""
from itertools import combinations, product
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "isolate64")]
from cohort_overlap import cohort_overlap, overlap_ns
from test_cohort80 import make_plan, report


class Overlap(unittest.TestCase):
    def test_tick_oracle(self):
        for intervals in product(list(combinations(range(1, 6), 2)), repeat=3):
            rows = [(str(i), *pair) for i, pair in enumerate(intervals)]
            before = list(rows)
            counts = [sum(a <= x < b for a, b in intervals) for x in range(1, 6)]
            expected = dict(span_ns=max(b for a, b in intervals) - min(a for a, b in intervals),
                            busy_ns=sum(n > 0 for n in counts),
                            overlap_ns=sum(n > 1 for n in counts), peak=max(counts))
            self.assertEqual(overlap_ns(rows), expected)
            self.assertEqual(rows, before)

    def test_bad_rows(self):
        for bad in ([], [("a", True, 9)], [("a", 9, 9)], [("a", 0, 9)],
                    [("", 1, 9)], [("a", 1, 3), ("a", 3, 5)],
                    [(str(i), 1, 5) for i in range(9)]):
            with self.assertRaises(ValueError):
                overlap_ns(bad)

    def test_simultaneous(self):
        plan = make_plan(8)
        reports = [report(e, 10**17) for e in reversed(plan)]
        self.assertEqual(cohort_overlap(plan, reports),
                         dict(span_ns=4, busy_ns=4, overlap_ns=4, peak=8))

    def test_reverse_delivery_no_overlap(self):
        plan = make_plan(3)
        reports = [report(e, 10 + i * 4) for i, e in enumerate(plan)]
        self.assertEqual(cohort_overlap(plan, reports[::-1]),
                         dict(span_ns=12, busy_ns=12, overlap_ns=0, peak=1))

    def test_wrong_identity_or_delivery(self):
        plan = make_plan(2)
        a, b = [report(e, 10) for e in plan]
        for rows in ([a], [b, b], [a, dict(b, rid="e" * 32)],
                     [a, dict(b, body_sha256=a["body_sha256"])],
                     [a, dict(b, ok=False)], [a, dict(b, completion_tokens=1)]):
            with self.assertRaises(ValueError):
                cohort_overlap(plan, rows)


if __name__ == "__main__":
    unittest.main()
