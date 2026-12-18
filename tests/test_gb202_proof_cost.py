"""PROOFCOST1. CPU-only replay of synthetic measurements."""

import sys
import unittest
from itertools import product
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from experiments.gb202 import proof_cost as pc
from experiments.gb202.capture_proof_cost import parse


class ProofCostTests(unittest.TestCase):
    def test_paired_statistics(self):
        def workers(values):
            return [{"calls": [[900, 2]] + [[v, 1]] * 39} for v in values]

        a = workers([2])
        b = workers([2, 4, 8, 24])
        self.assertEqual(pc.paired(a, b, "build"), 200)
        self.assertEqual(pc.paired(a, b, "verify"), 0)
        self.assertAlmostEqual(pc.paired(a, b, "sum"), 100 * (7 / 3 - 1))
        self.assertEqual(pc.p95([1000] + list(range(1, 20))), 19)

    def test_intersection_matches_integer_slots(self):
        # The second proof can overlap another worker's first proof.
        for offsets in product(range(4), repeat=4):
            workers = [{"calls": [[2, 1, i], [1, 2, i + 3]]} for i in offsets]
            for metric, slots in (
                ("build", {0, 1, 3}),
                ("verify", {2, 4, 5}),
                ("sum", set(range(6))),
            ):
                common = set.intersection(*({i + x for x in slots} for i in offsets))
                self.assertEqual(pc.common_ns(workers, range(2), metric), len(common))

    def test_incomplete_or_malformed(self):
        groups = pc.read()
        rows = [
            {"variant": v, "block": b, "cell": c, "workers": groups[v, b, c]}
            for v, b, c in pc.schedule()
        ]
        for invalid in (rows[:-1], rows[::-1], rows + rows[:1]):
            with self.assertRaises(ValueError):
                pc.validate(invalid)
        timed = groups["bounds", 1, "D"][0]["calls"]
        timed[1][2] = timed[0][2]
        with self.assertRaises(ValueError):
            pc.validate(rows)

    def test_stock_has_no_bounds(self):
        groups = pc.read()
        with self.assertRaises(ValueError):
            pc.common_ns(groups["stock", 1, "D"], range(40), "sum")
        with self.assertRaises(ValueError):
            parse(b"wrong fixture\nindex attempt build_ns verify_ns\n", "stock", 0)

    def test_pinned_capture(self):
        result = pc.summary(pc.read())
        base = result["stock"]
        self.assertEqual(sum(r["n"] for r in base["cells"].values()), 1560)
        self.assertAlmostEqual(base["cells"]["B"]["sum_ms"][1], 11.234932)
        self.assertAlmostEqual(base["cells"]["C"]["min_sum_ms"], 5.464315)
        self.assertAlmostEqual(
            base["change_pct"]["AB"]["median"]["sum"], 12.075086, places=5
        )
        self.assertAlmostEqual(
            base["change_pct"]["CD"]["median"]["sum"], 18.141085, places=5
        )
        four = base["change_pct"]["BD"]
        self.assertEqual(sum(b["p95_sum"] < 0 for b in four["blocks"]), 2)
        self.assertTrue(all(b["p95_verify"] > 0 for b in four["blocks"]))
        self.assertAlmostEqual(four["median"]["cpu_us"], 20.960982, places=5)
        trace = result["bounds"]["cells"]["D"]
        self.assertEqual(trace["first_four_ms"]["sum"], [0] * 4)
        self.assertTrue(all(t > 0 for t in trace["later_four_ms"]["sum"]))


if __name__ == "__main__":
    unittest.main()
