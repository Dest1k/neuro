# SPDX-License-Identifier: MIT
import csv
import os
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from replay380 import bounds, first_and_finish, replay, summarize


def report(slot, offset):
    a = offset
    return dict(rid=slot, start_ns=a+1, sent_ns=a+2, content_first_ns=a+4,
                finish_reason_ns=a+9, content_last_ns=a+9, usage_ns=a+10,
                done_ns=a+11, eof_ns=a+12, ok=True, error_free=True, digest_match=True,
                stream_id_consistent=True, assignment_match=True, answer_correct=True,
                reasoning_tokens=0, prompt_tokens=371, cached_tokens=256, max_tokens=192,
                completion_tokens=192, finish_reason="length", chunk_ns=[a+4, a+9],
                usage_samples=[[a+3, 0], [a+4, 1], [a+9, 192]])


class Replay(unittest.TestCase):
    def test_bounds(self):
        self.assertEqual(bounds(30, 25), (0, 0))
        self.assertEqual(bounds(30, 25, 5), (0, 5))
        self.assertEqual(bounds(30, 60, 5), (20, 40))
        self.assertEqual(bounds(30, 30), (0, 0))
        with self.assertRaises(ValueError):
            bounds(30, 60, True)

    def test_end_at_finish_not_done(self):
        a = report("a", 3)
        b = report("b", 0)
        self.assertEqual(summarize([a, b], ["a", "b"]),
                         dict(start_delta_ns=-3, sent_delta_ns=-3, first_delta_ns=-3, common_ns=2))
        self.assertEqual(summarize([report("a", 6), b], ["a", "b"])["common_ns"], 0)

    def test_wrong_stream(self):
        a = report("a", 0)
        for b, slots in ((a, ["a", "a"]), (report("b", 1), ["b", "a"])):
            with self.assertRaises(ValueError):
                summarize([a, b], slots)

    def test_missing_progress_terminal_only_and_reasoning(self):
        for change in (dict(content_first_ns=9), dict(reasoning_first_ns=3),
                       dict(usage_samples=[[3, 0], [4, None], [9, 192]]),
                       dict(usage_samples=[[3, 0], [4, 0], [9, 192]]),
                       dict(usage_samples=[[3, 0], [5, 1], [9, 192]]),
                       dict(stream_id_consistent=False), dict(answer_correct=False)):
            with self.assertRaises(ValueError):
                first_and_finish(dict(report("a", 0), **change))

    @unittest.skipUnless(os.getenv("NEURO_SCALE26"), "supply closed SCALE26 archive")
    def test_seven_bound_pairs(self):
        with (HERE / "client380.csv").open() as f:
            expected = [{k: v if k == "leg" else int(v) for k, v in row.items()}
                        for row in csv.DictReader(f)]
        actual = replay(Path(os.environ["NEURO_SCALE26"]))
        self.assertEqual(actual, expected)
        self.assertEqual(len(actual), 14)
        changed = sum(a["sent_delta_ns"] * b["sent_delta_ns"] < 0
                      for a, b in zip(actual[::2], actual[1::2]))
        self.assertEqual(changed, 5)


if __name__ == "__main__":
    unittest.main()
