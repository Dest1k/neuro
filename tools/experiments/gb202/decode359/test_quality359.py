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

    def test_pair506_visible_delivery_and_full_screen(self):
        pair = json.loads(Path(__file__).with_name("pair506.json").read_bytes())
        self.assertTrue(pair["delivery_confirmed"] and pair["observer_closed"])
        legs, durations = {}, {}
        for mode, name in (("C", "C"), ("observer", "OBS")):
            row = pair[name]
            phase = row["segments_ns"]
            counts = row["counts"]
            groups = row["groups_ns_since_sent_and_cumulative_count"]
            stamps = [t for t, _ in groups]
            gaps = [b - a for a, b in zip(stamps, stamps[1:])]
            self.assertEqual(len(gaps), 32)
            self.assertEqual(stamps[0], phase["headers"] + phase["first_text_after_headers"])
            self.assertEqual(sum(gaps), phase["first_to_last_text"])
            self.assertEqual(sum(phase.values()), row["client_ns"])
            offset = phase["admission"]
            stream = Stream(0, row["client_ns"], tuple((t + offset, n) for t, n in groups),
                            counts["prompt_tokens"], counts["cached_tokens"], counts["completion_tokens"])
            legs[mode] = Leg(pair["fixture"], name, mode, (stream,), True, None)
            metrics = measure(stream)
            self.assertEqual(metrics.group_sizes, (1,) + (6,) * 31 + (5,))
            self.assertEqual((metrics.worst_gap_ns, metrics.p95_gap_ns), tuple(gaps[:2]))
            # Only increments after the first delivery enter this diagnostic rate.
            remaining = groups[-1][1] - groups[0][1]
            self.assertEqual(remaining, 191)
            rate = Fraction(remaining * 10**9, sum(gaps))
            self.assertEqual(round(rate * 1000), 591773 if mode == "C" else 556653)
            durations[mode] = (metrics.ttfc_ns, gaps[0], gaps[1], sum(gaps[2:]),
                               phase["last_text_to_eof"], phase["eof_to_finish"])
        delta = tuple(o - c for o, c in zip(durations["observer"], durations["C"], strict=True))
        self.assertEqual(delta, (359631199, -7463260, 6526493, 21299786, 66023763, 30023))
        self.assertEqual(sum(delta), 446048004)
        screen = freeze(legs["C"]).compare(legs["observer"])
        self.assertFalse(screen["pilot_within_bounds"])
        self.assertIn("C/0/p95_gap_ns", screen["failures"])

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
