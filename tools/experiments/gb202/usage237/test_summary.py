# SPDX-License-Identifier: MIT
"""Recompute grouped SSE timing from relative observations only."""
import json
from pathlib import Path
from statistics import median
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from silence import silence
from usage import gaps


class Summary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads(Path(__file__).with_name("summary.json").read_bytes())
        cls.times, cls.counts = zip(*cls.data["chunks"], strict=True)

    def test_usage(self):
        self.assertEqual(self.data["prompt_tokens"], 371)
        self.assertEqual(self.data["choice_events"], 34)
        increments = gaps([0, *self.counts])
        self.assertEqual(increments, [1] + [6] * 31 + [5])
        self.assertEqual(sum(increments), self.data["total_generated"])
        self.assertEqual(self.counts[-1], 192)

    def test_counter_deficit(self):
        amount_ns = sum(t * n for t, n in zip(self.times, gaps([0, *self.counts]), strict=True))
        self.assertEqual(amount_ns, 304_401_636_419)
        previous = seen = 0
        integral = 0
        for t, count in self.data["chunks"]:
            integral += (t - previous) * (self.counts[-1] - seen)
            previous, seen = t, count
        self.assertEqual(integral, amount_ns)

    def test_arrival_gaps(self):
        intervals = gaps(self.times)
        self.assertEqual(len(intervals), 32)
        self.assertEqual(self.times[0], 902_703_088)
        self.assertEqual(sum(intervals), 1_075_183_153)
        self.assertEqual(self.data["done_ns"] - self.times[-1], 345_082)
        self.assertEqual(median(intervals), 24_322_202)
        rank = (95 * len(intervals) + 99) // 100
        self.assertEqual(rank, 31)
        self.assertEqual(sorted(intervals)[rank - 1], 79_623_768)
        observed = silence(intervals, 100_000_000)
        self.assertEqual(observed["longest_ns"], 113_127_634)
        self.assertEqual(observed["after_event"], 15)
        self.assertEqual(observed["excess_ns"], 13_127_634)


if __name__ == "__main__":
    unittest.main()
