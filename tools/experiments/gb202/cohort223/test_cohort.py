"""Synthetic independent-series cohort checks; no observed clients or ACKs."""
from fractions import Fraction
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))

from tools.experiments.gb202.cohort223.cohort import Series, clone_series, evaluate_cohorts
from tools.experiments.gb202.load211.load_model import Demand, Miner, Observation


def base_rows():
    return (Series("agent-a", (Demand(100, 200, "agent-a"), Demand(500, 600, "agent-a"))),
            Series("agent-b", (Demand(150, 250, "agent-b"),)))


def evaluate(base, observation, offsets, **options):
    miner = Miner(active_rate=0, resume_ns=options.pop("resume_ns", 75), retained=1)
    return evaluate_cohorts(base, observation, miner, miner, offset_variants=offsets,
                            **options)


class SeriesModel(unittest.TestCase):
    def test_clone_preserves_duration_and_internal_offsets(self):
        clone = clone_series(base_rows()[0], "independent", 50)
        self.assertEqual([(row.start_ns, row.end_ns) for row in clone.demands], [(50, 150), (450, 550)])
        self.assertEqual(clone.demands[1].start_ns - clone.demands[0].end_ns, 300)
        self.assertTrue(all(row.series == "independent" for row in clone.demands))

    def test_small_sample_actual_ratios(self):
        for count, total, ratio in ((1, 2, 2), (2, 3, Fraction(3, 2)),
                                    (3, 5, Fraction(5, 3)), (4, 6, Fraction(3, 2))):
            base = tuple(Series(f"series-{i}", (Demand(10 * i + 1, 10 * i + 2, f"series-{i}"),))
                         for i in range(count))
            offsets = [tuple(1000 + i for i in range(total - count))]
            result = evaluate(base, [Observation(0, 10000)], offsets)
            self.assertEqual(result[0]["total_clients"], total)
            self.assertEqual(result[0]["actual_client_ratio"], ratio)
            self.assertEqual(result[0]["actual_request_ratio"], ratio)
        base = base_rows()
        self.assertEqual(evaluate(base, [Observation(0, 1000)], [(50, 100)], ratio=(2, 1))[0]["actual_client_ratio"], 2)
        self.assertEqual(evaluate(base, [Observation(0, 1000)], [(50, 100, 150, 200)], ratio=(3, 1))[0]["actual_client_ratio"], 3)

    def test_overlap_resume_and_shift_sensitivity(self):
        first, second = evaluate(base_rows(), [Observation(0, 1000)], [(50,), (300,)])
        self.assertEqual(first["actual_client_ratio"], Fraction(3, 2))
        self.assertEqual(first["actual_request_ratio"], Fraction(5, 3))
        self.assertEqual(first["sources"], ("agent-a",))
        self.assertEqual(first["busy_ns"], 350)
        self.assertEqual(first["overlap_pairs"], 3)
        self.assertEqual(first["overlap_excess_ns"], 150)
        self.assertEqual(first["concurrent_time_ns"], 150)
        self.assertEqual(first["peak_concurrency"], 2)
        self.assertEqual(first["free_gaps_ns"], [(0, 50), (250, 450), (600, 1000)])
        self.assertEqual(first["load211"]["miners"]["neuro"]["useful_free_ns"], 450)
        self.assertEqual(second["busy_ns"], 450)
        self.assertEqual(second["load211"]["miners"]["neuro"]["useful_free_ns"], 200)
        self.assertNotEqual(first["load211"]["miners"]["neuro"]["useful_free_ns"],
                            second["load211"]["miners"]["neuro"]["useful_free_ns"])

    def test_three_identical_series_raise_peak_not_duration(self):
        base = (Series("one", (Demand(100, 200, "one"),)),)
        result = evaluate(base, [Observation(0, 1000)], [(100, 100)], ratio=(3, 1))[0]
        self.assertEqual(result["actual_client_ratio"], 3)
        self.assertEqual(result["busy_ns"], 100)
        self.assertEqual(result["overlap_excess_ns"], 200)
        self.assertEqual(result["concurrent_time_ns"], 100)
        self.assertEqual(result["peak_concurrency"], 3)
        durations = [row.end_ns - row.start_ns for row in
                     (base[0].demands[0], Demand(100, 200, "clone-a"), Demand(100, 200, "clone-b"))]
        self.assertEqual(durations, [100, 100, 100])

    def test_observation_holes_reject_clipped_series(self):
        base = (Series("agent", (Demand(100, 150, "agent"), Demand(400, 450, "agent"),)),)
        observation = [Observation(0, 200), Observation(300, 500)]
        with self.assertRaises(ValueError):
            evaluate(base, observation, [(350,)])
        # Both endpoints were visible, but a missing segment separates the requests.
        with self.assertRaises(ValueError):
            evaluate(base, observation, [(50,)])
        result = evaluate(base, [Observation(0, 500)], [(50,)])[0]
        self.assertEqual(result["load211"]["profile"], "all")

    def test_profiles_and_ack_remain_separate(self):
        for profile in ("work", "night"):
            result = evaluate(base_rows(), [Observation(0, 1000)], [(50,)],
                              profile=profile, min_confirmations=1)[0]
            self.assertEqual(result["profile"], profile)
            self.assertIsNone(result["load211"]["miners"]["neuro"]["confirmations_ok"])

    def test_actual_confirmations_only_apply_to_unchanged_base(self):
        actual = Miner(active_rate=0, accepted_shares=1)
        with self.assertRaises(ValueError):
            evaluate_cohorts(base_rows(), [Observation(0, 1000)], actual, actual,
                             offset_variants=[(50,)], min_confirmations=1)
        unchanged = evaluate_cohorts(base_rows(), [Observation(0, 1000)], actual, actual,
                                     ratio=(1, 1), offset_variants=[()], min_confirmations=1)[0]
        self.assertTrue(unchanged["load211"]["miners"]["neuro"]["confirmations_ok"])

    def test_same_observations_for_all_variants(self):
        base = tuple(Series(item.name, iter(item.demands)) for item in base_rows())
        variants = [(50,), (300,)]
        once = evaluate(base, iter([Observation(0, 1000)]), variants)
        self.assertEqual(once, evaluate(base_rows(), [Observation(0, 1000)], variants))
        with self.assertRaises(ValueError):
            Series("empty", iter(()))

    def test_gap_between_requests_inside_one_series(self):
        base = (Series("a", (Demand(0, 5, "a"), Demand(20, 25, "a"))),)
        windows = [Observation(0, 30), Observation(40, 100)]
        with self.assertRaises(ValueError):
            evaluate(base, windows, [(20,)])
        with self.assertRaises(ValueError):
            evaluate(base, [Observation(0, 10), Observation(20, 100)], [()], ratio=(1, 1))
        self.assertEqual(evaluate(base, [Observation(0, 10), Observation(10, 100)],
                                  [(20,)])[0]["overlap_pairs"], 1)

    def test_pair_count_against_brute_force(self):
        import random
        rng = random.Random(223)
        for _ in range(120):
            a = [rng.randrange(10) for _ in range(rng.randint(1, 22))]
            rows = [Demand(t, t + rng.randint(1, 6), str(i)) for i, t in enumerate(a)]
            base = tuple(Series(row.series, (row,)) for row in rows)
            r = evaluate(base, [Observation(0, 16)], [()], ratio=(1, 1))[0]
            pairs = sum(a.start_ns < b.end_ns and b.start_ns < a.end_ns
                        for i, a in enumerate(rows) for b in rows[:i])
            counts = [sum(a.start_ns <= t < a.end_ns for a in rows) for t in range(16)]
            self.assertEqual(r["overlap_pairs"], pairs)
            self.assertEqual(r["concurrent_time_ns"], sum(n >= 2 for n in counts))
            self.assertEqual(r["peak_concurrency"], max(counts))
            self.assertEqual(r["busy_ns"], sum(n > 0 for n in counts))

    def test_offset_table(self):
        cases = [
            ((1, 1), (), (3, 250, 50, 2, 1, 525, 290)),
            ((3, 2), (50,), (5, 350, 150, 2, 3, 450, 240)),
            ((3, 2), (300,), (5, 450, 50, 2, 1, 200, 20)),
            ((2, 1), (50, 100), (6, 350, 150, 3, 6, 450, 240)),
            ((2, 1), (300, 750), (6, 500, 100, 2, 2, 150, 0)),
            ((3, 1), (50, 100, 150, 200), (9, 450, 250, 4, 12, 350, 170)),
            ((3, 1), (300, 750, 400, 850), (9, 700, 200, 2, 4, 50, 0)),
        ]
        for ratio, offsets, expected in cases:
            r, = evaluate_cohorts(base_rows(), [Observation(0, 1000)], Miner(1, 75),
                                  Miner(1, 180), ratio=ratio, offset_variants=[offsets])
            m = r["load211"]["miners"]
            self.assertEqual((r["request_count"], r["busy_ns"], r["concurrent_time_ns"],
                              r["peak_concurrency"], r["overlap_pairs"],
                              m["neuro"]["useful_free_ns"], m["srb"]["useful_free_ns"]), expected)

    def test_invalid_inputs(self):
        with self.assertRaises(ValueError):
            Series("bad", (Demand(100, 200, "bad"), Demand(150, 160, "bad")))
        with self.assertRaises(ValueError):
            evaluate(base_rows(), [Observation(0, 1000)], [])
        with self.assertRaises(ValueError):
            evaluate(base_rows(), [Observation(0, 1000)], [(50,)], ratio=(1, 2))
        with self.assertRaises(ValueError):
            evaluate(base_rows(), [Observation(0, 1000)], [(True,)])
        colliding = (Series("agent", (Demand(1, 2, "agent"),)),
                     Series("agent-clone-0", (Demand(3, 4, "agent-clone-0"),)))
        with self.assertRaises(ValueError):
            evaluate(colliding, [Observation(0, 1000)], [(50,)])


if __name__ == "__main__":
    unittest.main()
