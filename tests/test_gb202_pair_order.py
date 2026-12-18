"""Cross-check order labels against synthetic visits, before averaging."""

from collections import defaultdict
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_analyze_gb202_probe as fixture
from experiments.gb202.pair_order import diagnose


class PairOrderTests(unittest.TestCase):
    def test_visit_order_before_averaging(self):
        # The two outer visits average 100 us, the two inner ones 125 us.
        # Neither the label nor the duration is derived from pair parity.
        for mode, generate, keys in (
            ("ptxas_pair", fixture.synthetic_ptxas, ("ptxas_o3", "ptxas_o1")),
            ("stripe_pair", fixture.synthetic_stripe, ("stripe2", "stripe3")),
        ):
            for cases in (fixture.CASES, *([case] for case in fixture.CASES)):
                shape = "all" if len(cases) > 1 else f"{cases[0][0]}x{cases[0][1]}"
                rows = generate(pairs=10, cases=cases)
                visits = defaultdict(list)
                start = 1_800_000_000_000_000_000
                for row in rows:
                    if row["type"] != "sample":
                        continue
                    order = visits[row["m"], row["n"], row["pair"]]
                    us = (90, 120, 130, 110)[len(order)]
                    order.append(dict(zip(keys, "AB"))[row["variant"]])
                    end = start + us * 1000 * row["reps"]
                    row.update(
                        start_unix_ns=start,
                        end_unix_ns=end,
                        event_ms=us * row["reps"] / 1000,
                        us_per_panel=us,
                        nominal_tmac_s=row["mac_per_panel"] / (us * 1e6),
                    )
                    start = end + 1000
                report = fixture.probe.analyze(
                    fixture.stream(rows), pairs=10, reps=16, sms=188, shape=shape, **{mode: True}
                )
                for panel in report["shapes"]:
                    m, n = panel["m"], panel["n"]
                    with self.subTest(mode=mode, shape=shape, m=m, n=n):
                        labels = ["".join(visits[m, n, i]) for i in range(10)]
                        self.assertEqual(labels, ["BAAB", "ABBA"] * 5)
                        values = panel["mirrored_us_per_panel"]
                        result = diagnose(dict(reversed(values.items())))
                        self.assertAlmostEqual(result["abba_median_pct"], -20)
                        self.assertAlmostEqual(result["baab_median_pct"], 25)
                        self.assertAlmostEqual(result["abba_minus_baab_pp"], -45)
                        self.assertAlmostEqual(result["first5_median_pct"], 25)
                        self.assertAlmostEqual(result["last5_median_pct"], -20)

    def test_time_shift_without_alternation(self):
        result = diagnose({"ptxas_o3": [100] * 5 + [120] * 5, "ptxas_o1": [100] * 10})
        self.assertAlmostEqual(result["first5_median_pct"], 0)
        self.assertAlmostEqual(result["last5_median_pct"], 20)
        # With five pairs per half the label counts in each half are 3:2.
        self.assertAlmostEqual(result["abba_minus_baab_pp"], 20)

    def test_unrepresentable_ratio(self):
        for a, b in ((1e308, 1e-308), (1e-308, 1e308), (1e308, 1)):
            with self.subTest(a=a, b=b), self.assertRaises(ValueError):
                diagnose({"stripe2": [a] * 10, "stripe3": [b] * 10})


if __name__ == "__main__":
    unittest.main()
