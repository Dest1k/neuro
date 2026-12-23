"""Simulated BOOTTIME only. No clients or engine."""
from copy import deepcopy
from hashlib import sha256
from itertools import combinations, product
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "isolate64")]
from cohort_overlap import client_pair, cohort_overlap, overlap_ns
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

    @staticmethod
    def bind(body, rid):
        return body[:-1] + b',"request_id":"' + rid.encode("ascii") + b'"}'

    def plan(self, bodies, offset):
        result = make_plan(len(bodies))
        for i, (entry, body) in enumerate(zip(result, bodies)):
            rid = f"{offset+i:032x}"
            entry.update(rid=rid, body_sha256=sha256(self.bind(body, rid)).hexdigest())
        return result

    def test_paired_clients(self):
        # Same payload in two positions, independent request IDs and clocks.
        for size in (1, 2, 8):
            bodies = [b'{"stream":true}'] * size
            a = self.plan(bodies, 1)
            b = self.plan(bodies, 100)
            if size > 1:
                for plan in (a, b):
                    plan[1].update(prompt_tokens=100, completion_tokens=10)
            ar = [report(e, 10 + i, finish_ns=100 + i)
                  for i, e in enumerate(a)]
            br = []
            for n, e in enumerate(b):
                base = 10**17 + n
                br.append(report(e, base, content_first_ns=base + 2 + n,
                                 done_ns=base + 30, eof_ns=base + 31,
                                 finish_ns=base + 75 - n))
            br.reverse()
            original = deepcopy((a, ar, b, br))
            self.assertEqual(client_pair(a, ar, b, br, prepared=bodies, bind_body=self.bind), {
                "a": cohort_overlap(a, ar), "b": cohort_overlap(b, br),
                "deltas": [dict(first_ns=i, finish_ns=-15-i) for i in range(size)],
            })
            self.assertEqual((a, ar, b, br), original)

    def test_client_mismatch(self):
        bodies = [b'{"n":1}', b'{"n":2}']
        a = self.plan(bodies, 1)
        ar = [report(e, 5) for e in a]
        b = self.plan(bodies, 100)
        for other in (b[:1], self.plan(bodies[::-1], 100), [a[0], b[1]],
                      [b[0], dict(b[1], body_sha256=a[1]["body_sha256"])],
                      [b[0], dict(b[1], prompt_tokens=1)],
                      [b[0], dict(b[1], completion_tokens=1)]):
            with self.assertRaises(ValueError):
                client_pair(a, ar, other, [report(e, 11) for e in other],
                            prepared=bodies, bind_body=self.bind)
        br = [report(e, 11) for e in b]
        for rows in ([br[0], br[0]], [br[0], dict(br[1], ok=False)]):
            with self.assertRaises(ValueError):
                client_pair(a, ar, b, rows, prepared=bodies, bind_body=self.bind)
        with self.assertRaises(ValueError):
            client_pair(a, ar, b, br, prepared=bodies[:1], bind_body=self.bind)


if __name__ == "__main__":
    unittest.main()
