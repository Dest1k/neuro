"""Regression tests for the eight closed scanner-call observations."""

from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from cost134 import fit, rows

POINTS = [
    (1, 6713792, 309440), (2, 5172073, 182562),
    (1, 6512486, 300855), (2, 5139579, 188884),
    (1, 6688569, 299713), (4, 4315581, 118819),
    (1, 6796129, 315011), (4, 4335841, 121234),
]


class Cost134Tests(unittest.TestCase):
    def test_fit_call_cost_and_width8_forecast(self):
        result = fit(POINTS)
        self.assertAlmostEqual(result["a_ns"], 3_567_313.333333333, places=7)
        self.assertAlmostEqual(result["b_ns"], 3_115_553.3333333335, places=7)
        self.assertAlmostEqual(result["call_ns"], 97_361.04166666667, places=8)
        self.assertAlmostEqual(result["forecast8_scan_ns"], 3_956_757.5, places=7)
        self.assertAlmostEqual(result["forecast8_timed_ns"], 4_076_784.0, places=7)
        self.assertAlmostEqual(result["outside4_ns"], 120_026.5, places=7)
        self.assertAlmostEqual(result["max_abs_residual_pct"],
                               2.6162154769571258, places=9)

    def test_order_does_not_change_model(self):
        self.assertEqual(fit(POINTS), fit(list(reversed(POINTS))))

    def test_scan_fraction_excludes_outside_time(self):
        documents = [dict(completed_per_timed_arm=32, rows=[
            dict(saved_ns=dict(timed_ns=1668597, scan_wall_ns=1541719,
                               outside_scan_ns=126878),
                 width1=dict(width=1, scan_wall_ns=6713792, outside_scan_ns=309440),
                 width2=dict(width=2, scan_wall_ns=5172073, outside_scan_ns=182562)),
            dict(saved_ns=dict(timed_ns=2553882, scan_wall_ns=2372988,
                               outside_scan_ns=180894),
                 width1=dict(width=1, scan_wall_ns=6688569, outside_scan_ns=299713),
                 width4=dict(width=4, scan_wall_ns=4315581, outside_scan_ns=118819)),
        ])]
        points, fractions = rows(documents)
        self.assertEqual(len(points), 4)
        self.assertEqual(fractions, [1541719 / 1668597, 2372988 / 2553882])
        self.assertGreater(fractions[0], .92)
        self.assertLess(fractions[0], .93)
        with self.assertRaises(ValueError):
            rows([dict(completed_per_timed_arm=16, rows=[])])

    def test_invalid_or_unidentifiable_observations_are_rejected(self):
        for points in ([], [(0, 100, 0)], [(1, 100, 0), (1, 200, 0)]):
            with self.subTest(points=points), self.assertRaises(ValueError):
                fit(points)


if __name__ == "__main__":
    unittest.main()
