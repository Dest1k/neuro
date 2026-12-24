# SPDX-License-Identifier: MIT
import unittest

from lease432 import schedule


NS = 1_000_000_000


def _valid_kwargs():
    return {
        "now_ns": NS,
        "work_seconds": 1,
        "quiesce_seconds": 300,
        "cold_seconds": 4460,
        "slack_seconds": 15,
    }


class TestLease432(unittest.TestCase):
    def test_minimum_reserves_and_deadline_offsets(self):
        result = schedule(
            now_ns=NS,
            work_seconds=1,
            quiesce_seconds=300,
            cold_seconds=4460,
            slack_seconds=15,
        )

        self.assertEqual(result, {
            "model_deadline_ns": 5_381 * NS,
            "wake_ns": 5_382 * NS,
            "due_ns": 5_688 * NS,
            "deadline_ns": 5_958 * NS,
        })
        self.assertEqual(
            result["wake_ns"] - result["model_deadline_ns"], 1 * NS)
        self.assertEqual(result["due_ns"] - result["wake_ns"], 306 * NS)
        self.assertEqual(
            result["deadline_ns"] - result["due_ns"], 270 * NS)

        custom = schedule(
            now_ns=NS,
            work_seconds=2,
            quiesce_seconds=1,
            cold_seconds=2,
            slack_seconds=3,
        )
        self.assertEqual(custom, {
            "model_deadline_ns": 613 * NS,
            "wake_ns": 614 * NS,
            "due_ns": 920 * NS,
            "deadline_ns": 1190 * NS,
        })
        for value in custom.values():
            self.assertIs(type(value), int)

    def test_ceiling_rounds_up(self):
        exact = schedule(now_ns=NS, work_seconds=1)
        rounded = schedule(now_ns=NS + 1, work_seconds=1)
        self.assertEqual(
            rounded["model_deadline_ns"] - exact["model_deadline_ns"],
            NS,
        )
        self.assertEqual(
            rounded["deadline_ns"] - exact["deadline_ns"],
            NS,
        )

    def test_63_bit_boundary(self):
        max_now_s = 9_223_366_079
        ok = schedule(now_ns=max_now_s * NS, work_seconds=1)
        self.assertEqual(
            ok["model_deadline_ns"], 9_223_371_459 * NS)
        self.assertEqual(ok["wake_ns"], 9_223_371_460 * NS)
        self.assertEqual(ok["due_ns"], 9_223_371_766 * NS)
        self.assertEqual(ok["deadline_ns"], 9_223_372_036 * NS)

        with self.assertRaises(ValueError):
            schedule(now_ns=max_now_s * NS + 1, work_seconds=1)

        with self.assertRaises(ValueError):
            schedule(now_ns=NS, work_seconds=10**10)
        with self.assertRaises(ValueError):
            schedule(now_ns=1 << 63, work_seconds=1)

    def test_positive_integer_inputs_and_bool_rejection(self):
        base = _valid_kwargs()
        for name in base:
            for bad in (0, -1, True, False, 1.0, "1"):
                with self.subTest(name=name, bad=bad):
                    kwargs = dict(base)
                    kwargs[name] = bad
                    with self.assertRaises(ValueError):
                        schedule(**kwargs)


if __name__ == "__main__":
    unittest.main()
