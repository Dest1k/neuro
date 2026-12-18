"""Saved MAINTBOOT1 observation limits and synthetic controls. No host checks."""

import errno
import sys
import unittest
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from experiments.gb202.maintenance_evidence import (
    CycleHistory,
    missing_phase,
    offset_bounds,
)

COVERED = CycleHistory("A", "first", True, False, 0, 0, 0, 0)


def phase(history=COVERED, **change):
    fields = {
        "boot": "A",
        "check": "first",
        "stage": "stat6",
        "error_number": errno.ENOENT,
    }
    return missing_phase(**(fields | change), history=history)


class MissingPhaseTests(unittest.TestCase):
    def test_error_class_and_later_existence_probe_do_not_locate_failure(self):
        for stage, number in [
            (None, None),
            ("exists6", None),
            ("stat6", None),
            ("stat6", errno.EACCES),
            ("stat1", errno.ENOENT),
            ("proc", errno.ENOENT),
        ]:
            with self.subTest(stage=stage, number=number):
                self.assertEqual(phase(stage=stage, error_number=number), "UNLOCATED")

    def test_distinct_covered_cases(self):
        self.assertEqual(phase(), "MISSING_BEFORE_CYCLE")
        self.assertEqual(
            phase(replace(COVERED, started=2, succeeded=2)), "MISSING_AFTER_CYCLE"
        )
        prior = replace(
            COVERED, previously_regular=True, covered_from_boot=False, started=None
        )
        self.assertEqual(phase(prior), "MISSING_AFTER_SEEN")

    def test_zero_successes_does_not_prove_zero_starts(self):
        for extra in ({}, {"failed": 1}, {"interrupted": 1}):
            with self.subTest(extra=extra):
                self.assertEqual(
                    phase(replace(COVERED, started=1, **extra)), "MISSING_CAUSE_UNKNOWN"
                )

    def test_history_must_match_the_observation(self):
        for h in (COVERED, replace(COVERED, previously_regular=True)):
            for change in (
                {"boot": "B"},
                {"check": "later"},
                {"check": ""},
                {"boot": None},
            ):
                with self.subTest(change=change):
                    self.assertEqual(phase(h, **change), "MISSING_CAUSE_UNKNOWN")
        self.assertEqual(phase(None), "MISSING_CAUSE_UNKNOWN")

    def test_gaps_and_invalid_counts_cannot_prove_absence(self):
        for change in (
            {"covered_from_boot": False},
            {"covered_from_boot": 1},
            {"previously_regular": None},
            {"previously_regular": 0},
            {"started": None},
            {"started": True, "succeeded": True},
            {"succeeded": 1},
            {"started": -1, "succeeded": -1},
            {"failed": False},
            {"interrupted": None},
            {"started": 2, "succeeded": 1, "failed": 1},
        ):
            with self.subTest(change=change):
                self.assertEqual(
                    phase(replace(COVERED, **change)), "MISSING_CAUSE_UNKNOWN"
                )


NS = 1_000_000_000


def bounds(**change):
    fields = {
        "sent_ns": 116 * NS,
        "guest_ns": 100 * NS,
        "received_ns": 117 * NS,
        "uncertainty_ns": 0,
        "same_boot": True,
        "stable_clocks": True,
    }
    return offset_bounds(**(fields | change))


class ClockTests(unittest.TestCase):
    def test_asymmetric_exchange_with_error(self):
        interval = bounds(uncertainty_ns=17)
        self.assertEqual(
            (interval.lower_ns, interval.upper_ns), (16 * NS - 17, 17 * NS + 17)
        )
        self.assertTrue(interval.inside_interval)

    def test_strict_boundaries_include_timestamp_uncertainty(self):
        for change in (
            {"sent_ns": 100 * NS},
            {"received_ns": 120 * NS},
            {"sent_ns": 100 * NS + 1, "uncertainty_ns": 1},
            {"received_ns": 120 * NS - 1, "uncertainty_ns": 1},
        ):
            with self.subTest(change=change):
                self.assertFalse(bounds(**change).inside_interval)
        self.assertTrue(
            bounds(sent_ns=100 * NS + 1, received_ns=120 * NS - 1).inside_interval
        )

    def test_unstable_or_incomplete_timing_is_unusable(self):
        for change in (
            {"stable_clocks": False},
            {"same_boot": False},
            {"uncertainty_ns": None},
            {"uncertainty_ns": -1},
            {"received_ns": 115 * NS},
            {"guest_ns": True},
        ):
            with self.subTest(change=change):
                self.assertIsNone(bounds(**change))


if __name__ == "__main__":
    unittest.main()
