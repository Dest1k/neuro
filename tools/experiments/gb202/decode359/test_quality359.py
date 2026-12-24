# SPDX-License-Identifier: MIT
from dataclasses import replace
from fractions import Fraction
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from quality359 import Leg, Stream, freeze, measure


def trial(name):
    stream = Stream(0, 1000, ((100, 1), (200, 7), (300, 10)), 371, 256, 10)
    return Leg("fixture-recipe", name, name, (stream, stream), True,
               None if name in ("C", "observer") else 5_000_000)


class Pilot(unittest.TestCase):
    def setUp(self):
        self.clean = trial("C")
        self.hold = trial("HOLD")
        self.partial = trial("partial")

    def test_separate_observer_and_partial(self):
        obs = freeze(self.clean)
        self.assertTrue(obs.compare(trial("observer"))["pilot_within_bounds"])
        with self.assertRaises(ValueError):
            obs.compare(self.partial)
        result = freeze(self.clean, self.hold).compare(self.partial)
        self.assertTrue(result["pilot_within_bounds"])
        self.assertIsNone(result["tail_acceptance"])
        self.assertEqual(result["cohort_tps"], Fraction(20 * 10**9, 1000))
        self.assertEqual(result["streams"][0].group_sizes, (1, 6, 3))

    def test_one_stalled_stream_despite_equal_total(self):
        a, b = self.partial.streams
        a = replace(a, groups=((100, 1), (206, 7), (300, 10)))
        result = freeze(self.clean, self.hold).compare(replace(self.partial, streams=(a, b)))
        self.assertIn("HOLD/0/p95_gap_ns", result["failures"])
        self.assertIn("C/0/worst_gap_ns", result["failures"])
        self.assertNotIn("C/cohort_tps", result["failures"])

    def test_faster_hold_reference_and_yield(self):
        a, b = self.hold.streams
        ref = replace(self.hold, streams=(replace(a, end=900), b))
        result = freeze(self.clean, ref).compare(replace(self.partial, max_yield_ns=5_000_001))
        self.assertEqual(result["failures"], ("yield", "HOLD/0/full_ns", "HOLD/0/delivered_tps"))

    def test_bad_evidence(self):
        a, b = self.partial.streams
        for changes in (dict(verified=False), dict(signature="other"), dict(max_yield_ns=None),
                        dict(streams=(b,)), dict(run="C"), dict(streams=(replace(a, cached=0), b)),
                        dict(streams=(replace(a, groups=((5, 1), (6, 9))), b))):
            with self.assertRaises(ValueError):
                freeze(self.clean, self.hold).compare(replace(self.partial, **changes))

    def test_historical_pair318_as_descriptive_data_only(self):
        path = Path(__file__).resolve().parent.parent / "window238/clients318-relative.json"
        data = json.loads(path.read_bytes())
        for leg in ("A52", "B63"):
            for c in data[leg]["clients"]:
                marks = c["marks_ns"]
                self.assertEqual(c["chunk_ns"][0], marks["content_first"])
                self.assertEqual(c["chunk_ns"][-1], marks["content_last"])
                self.assertEqual(c["usage_cumulative"][0], 0)
                groups = tuple(zip(c["chunk_ns"], c["usage_cumulative"][1:], strict=True))
                metrics = measure(Stream(marks["start"], marks["finish"], groups,
                                         c["prompt_tokens"], c["cached_tokens"], c["completion_tokens"]))
                self.assertEqual(metrics.worst_gap_ns, c["max_gap_ns"])
                self.assertEqual(metrics.groups, 33)


if __name__ == "__main__":
    unittest.main()
