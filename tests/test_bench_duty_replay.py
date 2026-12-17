"""Recorded permit boundaries and progress checks without a GPU or a pool."""
from bisect import bisect_right
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import bench_duty_replay as replay


class GrantReplay(unittest.TestCase):
    def setUp(self):
        plan, self.windows, self.end = replay.plan()
        self.rows = []
        count = 0
        for stamp in range(0, self.end + 1500, 50):
            duty = plan[bisect_right(plan, (stamp, 1001)) - 1][1]
            if stamp >= self.end + 350:
                duty = -1
            if duty == 1000 or any(lo <= stamp < lo + 50 for _, lo, _ in self.windows):
                count += 1
            self.rows.append((stamp, count, duty))

    def test_credit_first_attempt_once(self):
        self.assertEqual(self.windows, [(3000, 4801, 7146), (8146, 9940, 12245), (13245, 16227, 16739)])
        result = replay.summarize(self.rows, self.windows, self.end)
        self.assertEqual([x["partial"] for x in result], [1, 1, 1])
        self.assertTrue(all(x["hold"] == 0 and x["resume"] > 0 for x in result))

    def test_panel_work(self):
        count = self.rows[-1][1]
        for panel, tiles in (("square", 8192), ("compact", 61440), ("wide", 65536)):
            with self.subTest(panel=panel):
                rows = [f"NPROG1 {t*1_000_000} {n*tiles} {g}" for t, n, g in self.rows]
                rows.append(f"1 {count} {count*tiles} 0 0 0 0 0 0")
                result = replay.analyze("\n".join(rows).encode(), 24, 0, self.windows, self.end, panel)
                self.assertEqual(result["total"], count)
                self.assertAlmostEqual(result["resume_tmac_s"], 20*tiles*524288/1e12)
                self.assertGreater(result["partial_tmac_s"], 0)
                for bad in (1, -tiles, (count+1)*tiles):
                    corrupted = rows.copy()
                    corrupted[0] = f"NPROG1 0 {bad} 1000"
                    with self.assertRaises(ValueError):
                        replay.analyze("\n".join(corrupted).encode(), 24, 0, self.windows, self.end, panel)

    def test_bad_grant(self):
        for stamp in (3500, 5000, 7400, 18500):
            rows = [(t, n, 0 if duty else 1) if stamp == t else (t, n, duty)
                    for t, n, duty in self.rows]
            with self.assertRaises(ValueError):
                replay.summarize(rows, self.windows, self.end)

    def test_stalled_or_unauthorized(self):
        for start in (0, 3400, 18500):
            rows = [(t, n + int(t >= start) if start else 0, duty) for t, n, duty in self.rows]
            with self.assertRaises(ValueError):
                replay.summarize(rows, self.windows, self.end)

    def test_missing_progress(self):
        for rows in [self.rows[:-30], [r for r in self.rows if not 5000 < r[0] < 5500]]:
            with self.assertRaises(ValueError):
                replay.summarize(rows, self.windows, self.end)


if __name__ == "__main__":
    unittest.main()
