# SPDX-License-Identifier: MIT
"""Exclusive time by stage for a single thread, with independent wall and CPU clocks."""
from collections import defaultdict
from random import Random
import unittest

if __package__:
    from .selftime import selftime
else:
    from selftime import selftime


class SelfTime(unittest.TestCase):
    def test_nested_calls_ties_and_reused_stage(self):
        events = ((4, 12, 8), (2, 15, 8), (2, 16, 9), (-2, 18, 12),
                  (-2, 20, 12), (1, 21, 14), (-1, 21, 14), (-4, 23, 16))
        self.assertEqual(selftime(events), ((1, 1, 0, 0), (2, 2, 5, 4), (4, 1, 6, 4)))

    def test_independent_subtraction(self):
        # Build call trees with known inclusive spans. Subtract the entire time
        # of each child from its parent once, even for equal stage numbers.
        rng = Random(322)
        for _ in range(240):
            expected = defaultdict(lambda: [0, 0, 0])
            events = []
            wall = cpu = 0

            def visit(depth):
                nonlocal wall, cpu
                label = rng.randrange(1, 8)
                wall += rng.randrange(20)
                cpu += rng.randrange(13)
                start, thread = wall, cpu
                events.append((label, wall, cpu))
                child_wall = child_cpu = 0
                if depth:
                    for _ in range(rng.randrange(4)):
                        w, c = visit(depth - 1)
                        child_wall += w
                        child_cpu += c
                wall += rng.randrange(15)
                cpu += rng.randrange(10)
                events.append((-label, wall, cpu))
                expected[label][0] += 1
                expected[label][1] += wall - start - child_wall
                expected[label][2] += cpu - thread - child_cpu
                return wall - start, cpu - thread

            elapsed = visit(5)
            result = selftime(tuple(events))
            self.assertEqual(result, tuple((k, *expected[k]) for k in sorted(expected)))
            self.assertEqual(tuple(sum(row[i] for row in result) for i in [2, 3]), elapsed)

    def test_maximum_stack(self):
        high = 2**63 - 1
        events = ((32, 0, 0),) * 2048 + ((-32, high, high),) * 2048
        self.assertEqual(selftime(events), ((32, 2048, high, high),))
        with self.assertRaises(ValueError):
            selftime(((1, 0, 0), *events, (-1, high, high)))

    def test_bad_trace(self):
        start, stop = (1, 1, 1), (-1, 2, 2)
        for events in ((), (start,), [start, stop], (list(start), stop), (start, (1, 2)),
                       (start, start), (stop, start), (start, (-2, 2, 2)),
                       (start, stop, (2, 3, 3), (-2, 4, 4)),
                       (start, (2, 1, 1), stop, (-2, 2, 2))):
            with self.assertRaises(ValueError):
                selftime(events)
        for bad in ((0, 1, 1), (33, 1, 1), (True, 1, 1), (1, True, 1), (1, 1, 1.0),
                    (1, 0, 1), (1, 1, 0), (1, -1, 1), (1, 1, 2**63), (1, 2**63, 1)):
            with self.assertRaises(ValueError):
                selftime((start, bad, (-bad[0], 2**63-1, 2**63-1), (-1, 2**63-1, 2**63-1)))
