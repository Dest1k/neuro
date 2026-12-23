"""Simulated BOOTTIME only. No clients or engine."""
from copy import deepcopy
from hashlib import sha256
from itertools import combinations, product
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "isolate64")]
from cohort_overlap import (cache_matched_pair, cache_vector, client_pair, cohort_overlap,
                            matched_profile, overlap_ns)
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

    def test_cache_vector_by_enumeration(self):
        # Generate every allowed vector independently of the bounds algorithm.
        for size in (1, 2, 3):
            for bounds in product((1, 2, 3), repeat=size):
                plan = [dict(rid=str(i), prompt_tokens=p) for i, p in enumerate(bounds)]
                for observed in product(*(range(-1, p + 1) for p in bounds)):
                    reports = [dict(rid=str(i)) if v < 0 else dict(rid=str(i), cached_tokens=v)
                               for i, v in enumerate(observed)][::-1]
                    feasible = list(product(*(range(p + 1) if v < 0 else [v]
                                              for p, v in zip(bounds, observed))))
                    for hits in [None, *range(sum(bounds) + 2)]:
                        choices = [v for v in feasible if hits is None or sum(v) == hits]
                        if not choices:
                            with self.assertRaises(ValueError):
                                cache_vector(plan, reports, hits)
                        else:
                            expected = choices[0] if len(choices) == 1 else None
                            self.assertEqual(cache_vector(plan, reports, hits), expected)

    def test_cache_fields(self):
        p = dict(rid="one", prompt_tokens=371)
        r = dict(rid="one")
        for bad in (True, -1, 0.0, "0", 372):
            with self.assertRaises(ValueError):
                cache_vector([p], [dict(r, cached_tokens=bad)])
            with self.assertRaises(ValueError):
                cache_vector([p], [r], bad)
        for plan, reports in (([], []), ([p] * 9, [r] * 9), ([p], []),
                              ([p], [dict(r, cached_tokens=None)]),
                              ([dict(p, prompt_tokens=True)], [r]),
                              ([p, p], [r, r]), ([p, dict(p, rid="two")], [r, r]),
                              ([p], [dict(rid="other")]), ([p], [dict(rid=[])])):
            with self.assertRaises(ValueError):
                cache_vector(plan, reports)
        plan = make_plan(8)
        reports = tuple(dict(rid=e["rid"]) for e in reversed(plan))
        total = sum(e["prompt_tokens"] for e in plan)
        self.assertEqual(cache_vector(plan, reports, 0), (0,) * 8)
        self.assertEqual(cache_vector(plan, reports, total), tuple(range(100, 108)))
        self.assertIsNone(cache_vector(plan, reports, total - 1))

    def test_cache_matched_pair(self):
        bodies = [b'{"stream":true}'] * 2
        a, b = self.plan(bodies, 1), self.plan(bodies, 100)
        ar = [report(a[0], 10, cached_tokens=20), report(a[1], 15, cached_tokens=0)]
        br = [report(b[1], 35, cached_tokens=0), report(b[0], 30)]
        args = dict(prepared=bodies, bind_body=self.bind)
        original = deepcopy((a, ar, b, br))
        result = cache_matched_pair(a, ar, b, br, hits_b=20, **args)
        self.assertEqual(result.pop("cached_tokens"), (20, 0))
        self.assertEqual(result, client_pair(a, ar, b, br, **args))
        self.assertEqual((a, ar, b, br), original)
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            cache_matched_pair(a, ar, b, br, **args)
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            cache_matched_pair(a, [report(e, 10) for e in a], b, [report(e, 30) for e in b],
                               hits_a=20, hits_b=20, **args)
        with self.assertRaisesRegex(ValueError, "cache mismatch"):
            cache_matched_pair(a, ar, b, [dict(br[0], cached_tokens=20), br[1]],
                               hits_a=20, hits_b=20, **args)
        with self.assertRaisesRegex(ValueError, "incompatible"):
            cache_matched_pair(a, ar, b, br, hits_a=21, hits_b=20, **args)
        with self.assertRaises(ValueError):
            cache_matched_pair(a, ar, b, [dict(br[0], ok=False), br[1]], hits_b=20, **args)

    def test_profile(self):
        profile = dict(model_sha256="1" * 64, checks_sha256="e" * 64, mode="parallel",
                       offsets_ns=[0, 0, 2], running=0, waiting=0, peak=2)
        other = dict(profile, offsets_ns=(0, 0, 2), peak=3)
        expected = dict(mode="parallel", size=3, peak_a=2, peak_b=3)
        self.assertEqual(matched_profile(profile, other), expected)
        for key in profile:
            missing = profile.copy()
            del missing[key]
            with self.assertRaises(ValueError):
                matched_profile(missing, other)
        for changes in (dict(model_sha256="2" * 64), dict(checks_sha256="a" * 64),
                        dict(running=1), dict(waiting=1), dict(offsets_ns=[0, 0, 3]),
                        dict(mode="serial", peak=1)):
            with self.assertRaises(ValueError):
                matched_profile(profile, dict(other, **changes))
        for changes in (dict(model_sha256="a" * 63), dict(checks_sha256="z" * 64),
                        dict(running=False), dict(waiting=-1), dict(mode="serial"),
                        dict(peak=1), dict(peak=4), dict(peak=True), dict(mode="single"),
                        dict(offsets_ns=[0, 3, 2]), dict(offsets_ns=[0, False, 2])):
            bad = dict(profile, **changes)
            with self.assertRaises(ValueError):
                matched_profile(bad, bad)

    def test_measured_profile(self):
        payloads = [b'{"stream":true}'] * 3
        a, b = self.plan(payloads, 1), self.plan(payloads, 100)
        ar = [report(e, base, cached_tokens=0) for e, base in zip(a, [1, 2, 8])]
        br = [report(e, 40, cached_tokens=0) for e in reversed(b)]
        left = dict(model_sha256="0" * 64, checks_sha256="e" * 64, mode="parallel",
                    offsets_ns=[0, 0, 0], running=0, waiting=0, peak=2)
        right = dict(left, peak=3)
        args = dict(prepared=payloads, bind_body=self.bind)
        pair = cache_matched_pair(a, ar, b, br, profile_a=left, profile_b=right, **args)
        self.assertEqual(pair["profile"], dict(mode="parallel", size=3, peak_a=2, peak_b=3))
        wrong_size = dict(left, offsets_ns=[0] * 4)
        serial = dict(left, mode="serial", peak=1)
        for x, y in ((left, None), (right, right), (left, left), (serial, serial),
                     (wrong_size, dict(wrong_size, peak=3))):
            with self.assertRaises(ValueError):
                cache_matched_pair(a, ar, b, br, profile_a=x, profile_b=y, **args)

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
