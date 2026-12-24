# SPDX-License-Identifier: MIT
"""Synthetic histories. No captured output is needed."""
from itertools import count
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.reuse236.bench import parse, snapshots
from tools.experiments.gb202.reuse236.reuse import measure


class Reuse(unittest.TestCase):
    def test_equal_snapshots_and_append(self):
        raw = (b"NPROG1 1 4 0\nNRESUME1 5 4 3 2\nNPROG1 6 8 1000\n"
               b"NPROG1 7 11 0\nNPROG1 8 12")
        history = snapshots(raw)
        for i in (0, 2):
            self.assertIsNot(history[i], history[i + 1])
            self.assertEqual(history[i], history[i + 1])
        self.assertEqual(parse(history[0]), ([(1, 4, 0), (6, 8, 1000)], {5: (3, 4)}))
        self.assertEqual(parse(history[2])[0][-1], (7, 11, 0))
        calls = []

        def observe(data):
            calls.append(data)
            return parse(data)

        result = measure(observe, history, count(step=5).__next__)
        self.assertEqual(calls, history + history[::2])
        self.assertEqual(result, {"full_ns": [5]*4, "reuse_ns": [5]*4, "hits": 2})

    def test_resume_only_append(self):
        a = b"NPROG1 1 1 1\n"
        b = a + b"NRESUME1 6 5 4 3\n"
        self.assertNotEqual(parse(a)[1], parse(b)[1])
        self.assertEqual(measure(parse, [a, b], count().__next__)["hits"], 0)

    def test_bad_history_and_inputs(self):
        for history in ([], (b"a",), ["a"], [b"ab", b"a"], [b"a", b"b"]):
            with self.assertRaises(ValueError):
                measure(parse, history, count().__next__)
        with self.assertRaises(ValueError):
            snapshots(b"NPROG1 1 0 0\nNPROG1 2 0 0")
        for parser, timer in ((None, count().__next__), (parse, None)):
            with self.assertRaises(ValueError):
                measure(parser, [b"a"], timer)

    def test_clock_and_result_mismatch(self):
        for ticks in ([True], [1.5], [2, 1], [1, 2, 1]):
            with self.assertRaises(ValueError):
                measure(parse, [b"a"], iter(ticks).__next__)
        values = count()
        with self.assertRaisesRegex(ValueError, "second pass"):
            measure(lambda _: next(values), [b"a"], count().__next__)

    def test_parse_failure_propagates(self):
        with self.assertRaises(ValueError):
            measure(parse, [b"NPROG1 invalid\n"], count().__next__)


if __name__ == "__main__":
    unittest.main()
