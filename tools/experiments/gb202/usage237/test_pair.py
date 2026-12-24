# SPDX-License-Identifier: MIT
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from progress import milestones, pair
from test_usage import feed, run


class Pairs(unittest.TestCase):
    def test_usage_can_precede_text(self):
        a = run(feed())
        b = run(feed((1, 2, 5, 5)))
        self.assertEqual(milestones(b), [(8, 1), (12, 2), (23, 5)])
        result = pair(a, b)
        self.assertEqual(result["a"], result["b"])
        self.assertEqual(result["a"], dict(first_ns=12, done_ns=29, tail_ns=6,
                                           gap_p95_ns=11, gap_max_ns=11))
        self.assertEqual(result["counter"]["max_lead_ns"], 4)
        self.assertEqual(result["counter"]["max_lag_ns"], 0)

    def test_partially_missing(self):
        a = run(feed())
        for counts in ((None, None, None, 5), (0, None, 5, 5)):
            b = run(feed(counts))
            self.assertIsNone(pair(a, b)["counter"])
            self.assertEqual(pair(b, a)["a"]["gap_max_ns"], 11)

    def test_no_intervals(self):
        a = run(feed())
        b = dict(a, visible_gaps_ns=[], visible_events=1, last_content_ns=a["first_content_ns"])
        self.assertIsNone(pair(a, b)["b"]["gap_p95_ns"])

    def test_inconsistent_rows(self):
        a = run(feed())
        for kwargs in (dict(first_increment_ns=-1), dict(done_ns=22), dict(missing_usage=1),
                       dict(prompt_tokens=5), dict(token_increments=[1, 3]),
                       dict(increment_gaps_ns=[]), dict(visible_events=4),
                       dict(visible_gaps_ns=[False]), dict(first_content_ns=1)):
            with self.assertRaises(ValueError):
                pair(a, dict(a, **kwargs))
