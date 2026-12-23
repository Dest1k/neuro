"""Independent tick-based oracle for completed BOOTTIME spans. CPU only."""
from itertools import combinations_with_replacement, product
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fresh_cost import delivery_breakdown, fresh_breakdown, fresh_cost, isolation_cost


class Delivery(unittest.TestCase):
    marks = dict(delivered=[2, 3], wait=[4, 6], parallel=[6, 14], final_read=[16, 17],
                 status_before=[6, 7], metrics=[7, 8], status_after=[9, 10],
                 timer=[7, 9], verifier=[8, 11], firewall=[7, 13])

    def test_partition(self):
        result = delivery_breakdown(1, 19, self.marks)
        self.assertEqual(result["parts_ns"], dict(
            before_delivered=1, delivered=1, before_wait=1, wait=2,
            before_parallel=0, parallel=8, before_final_read=2, final_read=1,
            after_final_read=2))
        self.assertEqual(sum(result["parts_ns"].values()), result["total_ns"])
        self.assertEqual(result["firewall_tail_ns"], 2)

    def test_tail_excludes_late_start_and_other_work(self):
        for a, b in combinations_with_replacement(range(6, 15), 2):
            for other in ("timer", "verifier", "status_after"):
                marks = dict(self.marks, firewall=[a, b])
                marks[other] = [9, 12]
                expected = len(set(range(a, b)) - set(range(6, 12)))
                self.assertEqual(delivery_breakdown(1, 19, marks)["firewall_tail_ns"], expected)

    def test_invalid_bounds(self):
        for start, stop in ((False, 19), (3, 19), (0, 16)):
            with self.assertRaises(ValueError):
                delivery_breakdown(start, stop, self.marks)
        for k in self.marks:
            for bad in (None, [1], [True, 7], [5, 4], [4, 15]):
                with self.assertRaises(ValueError):
                    delivery_breakdown(1, 19, {**self.marks, k: bad})
        with self.assertRaises(ValueError):
            delivery_breakdown(1, 19, dict(self.marks, metrics=[6, 9]))


def stamps(a, b, c, d):
    return dict(begin=0, protected=1, settled=2, marker=3, engine_start=a,
                status_before=a, metrics=b, status_after=b, isolation_start=c,
                isolation_end=d, joined=11, settled_after=12, marker_after=13, end=14)


class Spans(unittest.TestCase):
    def test_isolation_split(self):
        row = stamps(4, 10, 3, 11)
        expected = fresh_breakdown(row)
        for mark in range(3, 12):
            marked = dict(row, isolation_listed=mark)
            self.assertEqual(isolation_cost(marked),
                             dict(list_ns=mark - 3, validate_ns=11 - mark, total_ns=8))
            self.assertEqual(fresh_breakdown(marked), expected)
        for broken in (None, row, dict(row, isolation_listed=2), dict(row, isolation_listed=12),
                       dict(row, isolation_start=False, isolation_listed=5)):
            with self.assertRaises(ValueError):
                isolation_cost(broken)

    def test_intervals(self):
        intervals = list(combinations_with_replacement(range(3, 12), 2))
        for (a, b), (c, d) in product(intervals, repeat=2):
            engine, isolation = set(range(a, b)), set(range(c, d))
            row = stamps(a, b, c, d)
            saved = row.copy()
            self.assertEqual(fresh_cost(row), dict(
                total_ns=14, engine_ns=len(engine), isolation_ns=len(isolation),
                overlap_ns=len(engine & isolation),
                outside_ns=len(set(range(14)) - engine - isolation),
                engine_tail_ns=sum(t >= d for t in engine),
                isolation_tail_ns=sum(t >= b for t in isolation)))
            parts = fresh_breakdown(row)["parts_ns"]
            self.assertEqual(parts["isolation_only"], len(isolation - engine))
            self.assertEqual(parts["between_branches"], max(0, c - b, a - d))
            self.assertTrue(all(v >= 0 for v in parts.values()))
            self.assertEqual(sum(parts.values()), 14)
            self.assertEqual(row, saved)

    def test_components(self):
        row = dict(stamps(4, 10, 3, 11), status_before=5, metrics=8)
        cost = fresh_breakdown(row)
        parts = cost["parts_ns"]
        self.assertEqual((parts["status_before"], parts["metrics"], parts["status_after"]),
                         (1, 3, 2))
        self.assertEqual(parts["isolation_only"], 2)
        self.assertEqual(cost["isolation_tail_ns"], 1)
        self.assertEqual(sum(parts.values()), cost["total_ns"])

    def test_absolute_timestamps(self):
        row = stamps(3, 10, 4, 6)
        self.assertEqual(fresh_cost({k: v + 10**18 for k, v in row.items()}), fresh_cost(row))

    def test_incomplete_or_unordered(self):
        row = stamps(4, 9, 5, 10)
        for key in row:
            partial = row.copy()
            del partial[key]
            for bad in (partial, {**row, key: False}, {**row, key: -1}):
                with self.assertRaises(ValueError):
                    fresh_cost(bad)
        for changes in (dict(metrics=2), dict(marker_after=11), dict(isolation_start=2),
                        dict(isolation_end=12), dict(isolation_end=4), dict(end=11)):
            with self.assertRaises(ValueError):
                fresh_cost({**row, **changes})


if __name__ == "__main__":
    unittest.main()
