"""No site access. Reproduce the strict schedule boundary in microseconds."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from window_budget import ARCHIVE
from timer_horizon import Conflict, conflicts


def row(unit, due):
    return {"unit": unit + ".timer", "next": due}


class TimerHorizon(unittest.TestCase):
    def setUp(self):
        self.now = 1_800_000_000_000_000
        self.limit = self.now + 310_000_000
        self.required = [row(name, self.limit + 900_000_000)
                         for name in ("apt-daily", "fwupd-refresh")]

    def review(self, *rows, delay=0):
        return conflicts(self.required + list(rows), plan=ARCHIVE, sampled_us=self.now,
                         preparation_us=delay)

    def test_strict_boundary_and_overdue(self):
        for delta in (-311_000_000, -1, 0, 1):
            with self.subTest(delta=delta):
                due = self.limit + delta
                self.assertEqual(self.review(row("example", due)),
                                 [Conflict("example.timer", due, delta)] if delta <= 0 else [])

    def test_preparation_consumes_margin(self):
        due = self.limit + 4_000_000
        self.assertEqual(self.review(row("summary", due)), [])
        self.assertEqual(self.review(row("summary", due), delay=4_000_000),
                         [Conflict("summary.timer", due, 0)])

    def test_schedule_advances_between_reads(self):
        delay = 4_000_000
        due = self.limit + delay + 1
        rows = self.required + [row("summary", due)]
        self.assertEqual(conflicts(rows, plan=ARCHIVE, sampled_us=self.now, preparation_us=delay), [])
        later = self.now + delay
        self.assertEqual(conflicts(rows, plan=ARCHIVE, sampled_us=later, preparation_us=0), [])
        rows[-1]["next"] -= 1
        self.assertEqual(conflicts(rows, plan=ARCHIVE, sampled_us=later, preparation_us=0),
                         [Conflict("summary.timer", due - 1, 0)])

    def test_same_schedule_but_elapsed_time_exceeds_reserve(self):
        delay = 4_000_000
        due = self.limit + delay + 1
        rows = self.required + [row("summary", due)]
        self.assertEqual(conflicts(rows, plan=ARCHIVE, sampled_us=self.now, preparation_us=delay), [])
        late = self.now + delay + 2
        self.assertEqual(conflicts(rows, plan=ARCHIVE, sampled_us=late, preparation_us=0),
                         [Conflict("summary.timer", due, -1)])

    def test_all_conflicts_and_exact_exemption(self):
        hits = self.review(row("sysstat-collect", self.now), row("later", self.limit),
                           row("sysstat-summary", self.now), row("inactive", None),
                           row("disabled", 0))
        self.assertEqual([x.unit for x in hits], ["sysstat-summary.timer", "later.timer"])

    def test_later_schedule_cannot_overwrite_first_observation(self):
        saved = self.review(row("first", self.limit))
        self.assertEqual(self.review(row("first", self.limit + 86_400_000_000)), [])
        self.assertEqual(saved, [Conflict("first.timer", self.limit, 0)])

    def test_missing_duplicate_or_malformed(self):
        for bad in (row("bad", True), row("bad", -1), row("bad", 1.5),
                    row("apt-daily-upgrade", self.limit + 1), self.required[0]):
            with self.assertRaises(ValueError):
                self.review(bad)
        self.required.pop()
        with self.assertRaises(ValueError):
            self.review()

    def test_no_negative_reserve(self):
        with self.assertRaises(ValueError):
            self.review(delay=-1)


if __name__ == "__main__":
    unittest.main()
