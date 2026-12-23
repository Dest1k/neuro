"""Closed B26/B29 fresh26 budget regression tests."""

from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from age130 import budget


def settled(start, end, record):
    return {"spans_ns": {"parallel": [start, end]}, "t": [0, record]}


def success(begin, end, isolation_start, isolation_end):
    return {"fresh88_ns": {"begin": begin, "end": end,
                          "isolation_start": isolation_start,
                          "isolation_end": isolation_end}}


def wresume(admitted, grant):
    proof = {str(i): {"first_admitted_ns": value} for i, value in enumerate(admitted)}
    handoff = {str(i): {"settled_to_grant": grant} for i in range(len(admitted))}
    return {"proof": proof, "handoff_ns": handoff}


class Age130Tests(unittest.TestCase):
    def test_b29_record_margin_and_second_tail(self):
        result = budget(
            settled(268281151679751, 268281326847531, 268281331243031),
            success(268281352679256, 268281526964227,
                    268281354976187, 268281525234298),
            wresume([268281555855778, 268281556338798,
                     268281555466954, 268281555466991], 181887620))
        self.assertEqual(result["first_parallel_ns"], 175_167_780)
        self.assertEqual(result["first_record_ns"], 179_563_280)
        self.assertEqual(result["first_record_margin_ns"], 436_720)
        self.assertEqual(result["second_full_ns"], 174_284_971)
        self.assertEqual(result["second_isolation_ns"], 170_258_111)
        self.assertEqual(result["second_tail_to_first_admitted_ns"],
                         dict(min=28_502_727, max=29_374_571))
        self.assertEqual(result["age_to_first_admitted_ns"],
                         dict(min=202_787_698, max=203_659_542))
        self.assertFalse(result["publication_timestamp_known"])
        self.assertEqual(result["worker_settled_to_grant_ns"], [181887620])

    def test_b26_same_clock_arithmetic(self):
        result = budget(
            settled(266603690675739, 266603864382919, 266603867948690),
            success(266603894442894, 266604067947966,
                    266603896266499, 266604065894430),
            wresume([266604096371210, 266604097200314,
                     266604096728755, 266604096746943], 182280464))
        self.assertEqual(result["first_parallel_ns"], 173_707_180)
        self.assertEqual(result["first_record_ns"], 177_272_951)
        self.assertEqual(result["first_record_margin_ns"], 2_727_049)
        self.assertEqual(result["second_full_ns"], 173_505_072)
        self.assertEqual(result["second_isolation_ns"], 169_627_931)
        self.assertEqual(result["second_tail_to_first_admitted_ns"],
                         dict(min=28_423_244, max=29_252_348))
        self.assertEqual(result["age_to_first_admitted_ns"],
                         dict(min=201_928_316, max=202_757_420))

    def test_missing_or_nonmonotonic_evidence_is_rejected(self):
        good = [settled(10, 20, 30), success(30, 40, 31, 39), wresume([50], 5)]
        self.assertTrue(budget(*good)["publication_timestamp_known"] is False)
        with self.assertRaises(ValueError):
            budget(good[0], good[1], wresume([], 5))
        with self.assertRaises(ValueError):
            budget(good[0], good[1], wresume([29], 5))


if __name__ == "__main__":
    unittest.main()
