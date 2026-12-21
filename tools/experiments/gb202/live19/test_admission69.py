"""ADMISSION69 two-phase checks using the real Phases implementation."""
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "isolate64"), str(HERE.parent / "admission69")]
from probe import final_binding, open_reasons, stage_reasons
from test_account68 import Feed

PID, GEN = 42, "a" * 32


def open_case(unknown):
    floor = dict(at=100_000, open=True, interval=None, revision=17,
                 admitted=4 + unknown, completed=3, active=1,
                 pending=1, refused=1, unknown=unknown)
    row = dict(pid=PID, generation=GEN, interval=None, revision=17, at=2_000_000,
               admitted=6 + unknown, completed=4, active=2,
               pending=1, refused=1, unknown=unknown)
    return row, 1_999_999, 2_000_099, floor, floor


def final_case(unknown):
    feed = Feed()
    for _ in range(unknown):
        feed.admission.finish(feed.request(), False)
    base = feed.baseline()
    tokens = [feed.request(), feed.request()]
    return feed, base, tokens


def close_interval(feed):
    feed.interval = [feed.at + 500_000, feed.at + 110_000_000_000]
    return tuple(feed.interval)


class Admission69(unittest.TestCase):
    def test_open_activity_pending_and_history_growth_are_deferred(self):
        row, lo, hi, floor, last = open_case(4)
        row.update(active=2, pending=1, unknown=6, admitted=12)
        self.assertCountEqual(stage_reasons(row, lo, hi, floor, last),
                              ("unknown_growth", "pending"))
        self.assertEqual(open_reasons(row, lo, hi, floor, last), [])

    def test_high_water_reset_and_counter_regressions_are_preserved(self):
        row, lo, hi, floor, last = open_case(4)
        high = dict(last, at=150_000, unknown=6, completed=0, active=0, admitted=6)
        self.assertCountEqual(stage_reasons(row, lo, hi, floor, high), ["pending"])
        self.assertEqual(open_reasons(row, lo, hi, floor, high), ["unknown_reset"])
        regressed = dict(last, at=150_000, completed=7, active=0, admitted=11)
        self.assertCountEqual(open_reasons(row, lo, hi, floor, regressed),
                              ["admitted_regression", "completed_regression"])

    def test_reset_and_every_other_open_guard_is_preserved(self):
        row, lo, hi, floor, last = open_case(4)
        row.update(interval=[1, 10], revision=18, unknown=3, admitted=9,
                   pending=1, refused=0)
        reasons = open_reasons(row, lo - 2_000_000, hi + 50_000_000, floor, last)
        self.assertCountEqual(reasons, ("closed", "revision", "unknown_reset",
                                        "refused_regression", "stale", "slow"))

    def test_final_binding_is_rebuilt_after_isolation(self):
        feed, base, tokens = final_case(6)
        lease = close_interval(feed)
        feed.pending = 1
        feed.admission.finish(tokens[0], True)
        row, lo, hi = feed()
        with self.assertRaises(ValueError):
            final_binding(row, lo, hi, PID, GEN, lease, (PID, GEN, row["at"], 6))
        feed.admission.finish(tokens[1], True)
        feed.pending = 0
        row, lo, hi = feed()
        with self.assertRaises(ValueError):
            final_binding(row, lo, hi, PID, GEN, lease, base["reconciled"])
        witness = final_binding(row, lo, hi, PID, GEN, lease, (PID, GEN, row["at"], 6))
        self.assertEqual((witness.phase, witness.delta), ("idle", (0, 0)))
        self.assertEqual((row["active"], row["pending"], row["unknown"]), (0, 0, 6))

    def test_final_unknown_growth_or_reset_is_not_carried_from_open(self):
        for unknown in (5, 7):
            with self.subTest(unknown=unknown):
                feed, base, tokens = final_case(6)
                if unknown == 7:
                    feed.admission.finish(feed.request(), False)
                else:
                    feed.admission.completed += 1
                    feed.admission.unknown -= 1
                lease = close_interval(feed)
                for token in tokens:
                    feed.admission.finish(token, True)
                row, lo, hi = feed()
                with self.assertRaises(ValueError):
                    final_binding(row, lo, hi, PID, GEN, lease, (PID, GEN, row["at"], 6))


if __name__ == "__main__":
    unittest.main()
