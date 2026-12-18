"""Recompute the 5 ms deadline bounds on the published PROFILE1 slow subset."""

import json
import unittest
from decimal import Decimal
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "docs/gb202-first-hit-20261218.json"


class ServerDeadlineTest(unittest.TestCase):
    def test_deadline_with_fixed_stage_start(self):
        data = json.loads(SOURCE.read_bytes(), parse_float=Decimal)
        self.assertEqual((data["stop_observations"], data["stopped_on_hit"]), (32, 13))
        rows = data["slow_stops"]
        self.assertEqual(len(rows), 6)
        self.assertEqual({(r["epoch"], r["gpu"]) for r in rows},
                         {(1, 0), (1, 1), (2, 2), (7, 0), (7, 2), (7, 3)})
        deadline = Decimal(5)
        late_build = set()
        late_verify_only = set()
        tails, budgets, rates = [], [], []
        for r in rows:
            start, built, verified, ack = (r[name + "_ms"] for name in
                                          ("before_proof", "after_proof", "after_verify", "ack"))
            self.assertTrue(r["done_ms"] <= start < built < verified <= ack)
            self.assertLess(start, deadline)
            self.assertGreater(verified, deadline)
            tails.append((ack - verified) * 1000)
            # Optimistic bound, with zero post-verdict cost. Times are offsets
            # from request ingress, so work started before ingress counts too.
            budget = deadline - start
            if built > deadline:
                late_build.add((r["epoch"], r["gpu"]))
            if verified - built > budget:
                late_verify_only.add((r["epoch"], r["gpu"]))
            if start >= 0:
                budgets.append(budget)
                rates.append((verified - start) / budget)

        self.assertEqual(len(late_build), 5)
        self.assertEqual(late_verify_only, {(2, 2), (7, 2), (7, 3)})
        self.assertEqual((min(tails), max(tails)), (Decimal("21.318"), Decimal("23.096")))
        self.assertEqual(sorted(budgets), list(map(Decimal, ("3.054836", "3.384252", "4.534587"))))
        self.assertEqual(sorted(round(v, 2) for v in rates),
                         list(map(Decimal, ("4.42", "5.97", "6.49"))))
