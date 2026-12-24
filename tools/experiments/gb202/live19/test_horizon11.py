"""Exercise operator elapsed time separately from the guest timer schedule."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from window_budget import ARCHIVE
from timer_horizon import PREPARATION_US, check_age, diagnosis


class Horizon(unittest.TestCase):
    def setUp(self):
        self.sampled = 1_800_000_000_000_000
        self.limit = self.sampled + 415_000_000
        self.data = [{"unit": name + ".timer", "next": self.limit + 1}
                     for name in ("apt-daily", "fwupd-refresh", "example")]

    def test_exact_limit_is_ineligible(self):
        self.assertEqual(PREPARATION_US, 105_000_000)
        self.assertEqual(diagnosis(self.data, self.sampled, plan=ARCHIVE), [])
        self.data[-1]["next"] -= 1
        hit, = diagnosis(self.data, self.sampled, plan=ARCHIVE)
        self.assertEqual(hit["remaining_us"], 415_000_000)
        self.assertEqual(hit["margin_us"], 0)

    def test_first_row_survives_a_schedule_change(self):
        self.data[-1].update(next=self.limit - 42, last=123)
        hit, = diagnosis(self.data, self.sampled, plan=ARCHIVE)
        self.data[-1].update(next=self.limit + 1, last=456)
        self.assertEqual(diagnosis(self.data, self.sampled, plan=ARCHIVE), [])
        self.assertEqual(hit["row"]["last"], 123)
        self.assertEqual(hit["row"]["next"], hit["due_us"])
        self.assertEqual(hit["margin_us"], -42)

    def test_budget_is_cumulative(self):
        origin = 900_000_000
        for stage, limit in (("spend", 20), ("stage", 25), ("ready", 62), ("checked", 100)):
            with self.subTest(stage=stage):
                boundary = origin + limit * 1_000_000_000
                check_age(origin, boundary - 1, stage)
                for invalid in (origin - 1, boundary, boundary + 1, True):
                    with self.assertRaises(RuntimeError):
                        check_age(origin, invalid, stage)


if __name__ == "__main__":
    unittest.main()
