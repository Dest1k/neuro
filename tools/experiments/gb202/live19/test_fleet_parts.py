"""Accounting tests for isolated, already verified rank counters."""
from copy import deepcopy
from fractions import Fraction
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fleet_parts import fleet_parts
from group_rate import group_rate

UNIT = 524288
SECOND = 1_000_000_000


def row(root, tiles, active, start=0, end=4):
    return dict(root=root, tiles=tiles, active_ns=active * SECOND,
                start_ns=start * SECOND, end_ns=end * SECOND)


class Parts(unittest.TestCase):
    def test_different_duties(self):
        ranks = ("0", "1")
        a = {"0": row("a", 4, 1), "1": row("b", 3, 3)}
        b = {"0": row("c", 12, 3), "1": row("d", 1, 1)}
        # Same mean duty and same sum of active rates. Their products differ.
        result = fleet_parts(ranks, a, b)
        self.assertEqual(result["active_effect"], 0)
        self.assertEqual(result["duty_effect"], UNIT * Fraction(3, 2))
        self.assertEqual(result["by_rank"]["0"]["delta"], 2 * UNIT)
        self.assertEqual(result["by_rank"]["1"]["delta"], -UNIT // 2)

    def test_common_denominator(self):
        ranks = ("0", "1")
        a = {"0": row("a", 4, 4), "1": row("b", 4, 4)}
        b = {"0": row("c", 4, 4), "1": row("d", 4, 4, 1, 5)}
        result = fleet_parts(ranks, a, b)
        self.assertEqual(result["active_effect"], 0)
        self.assertEqual(result["duty_effect"], -UNIT * Fraction(2, 5))

    def test_exact_reversible_sum(self):
        for size in (1, 2, 4):
            ranks = tuple(map(str, range(size)))
            a = {r: row("a"+r, int(r), 1+int(r)) for r in ranks}
            b = {r: row("b"+r, 17+int(r), 3, int(r), 7) for r in ranks}
            original = deepcopy((a, b))
            result = fleet_parts(ranks, a, b)
            reverse = fleet_parts(ranks, b, a)
            self.assertEqual(result["delta"], group_rate(ranks, b)["elapsed_hps"]
                             - group_rate(ranks, a)["elapsed_hps"])
            self.assertEqual(result["delta"], result["active_effect"] + result["duty_effect"])
            for name in ("delta", "active_effect", "duty_effect"):
                self.assertIsInstance(result[name], Fraction)
                self.assertEqual(result[name], -reverse[name])
                self.assertEqual(result[name], sum(v[name] for v in result["by_rank"].values()))
            self.assertEqual(original, (a, b))

    def test_bad_rows(self):
        ranks = ("0", "1")
        good = {"0": row("a", 4, 1), "1": row("b", 3, 3)}
        for bad in ({"0": good["0"]}, {**good, "1": row("a", 1, 1)},
                    {**good, "1": row("c", 3, 1, 4, 5)}):
            with self.assertRaises(ValueError):
                fleet_parts(ranks, good, bad)


if __name__ == "__main__":
    unittest.main()
