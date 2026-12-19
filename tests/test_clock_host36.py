"""Offline relationships for the archived readings. No clock control or admission."""

import csv
import json
import unittest
from pathlib import Path

DOCS = Path(__file__).resolve().parents[1] / "docs"


class HostReadings(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((DOCS / "gb202-clockhost36-20261219.json").read_text())
        with (DOCS / "gb202-clockfirst35-20261219.csv").open(
            encoding="utf-8", newline=""
        ) as handle:
            cls.previous = list(csv.DictReader(handle))

    def test_no_current_source(self):
        data = self.data
        self.assertEqual(data["host_reads"], 3)
        self.assertFalse(data["host_synced"])
        self.assertFalse(data["guest_synced"])
        self.assertEqual(
            (data["selected"], data["reach"], data["unresolved"]), (0, 0, 8)
        )
        self.assertEqual(data["journal_entries"], [7, 7, 7])
        self.assertEqual(data["unchanged_units"], 6)

    def test_nested_reads_no_symmetry_assumption(self):
        self.assertEqual(len(self.data["paired_reads"]), 2)
        for row in self.data["paired_reads"]:
            width = row["host_elapsed_ns"] - row["guest_elapsed_ns"]
            self.assertGreater(width, 0)
            self.assertEqual(
                row["guest_ahead_high_ns"] - row["guest_ahead_low_ns"], width
            )
            self.assertGreater(row["guest_ahead_low_ns"], 17_000_000_000)
            self.assertLess(row["guest_ahead_high_ns"], 20_000_000_000)

    def test_earlier_external_transmission_precedes_later_host_read(self):
        # T4 + (T3 - T4 - E) - H_after. Both bounds concern the same historical read.
        bounds = []
        for row, old in zip(
            self.data["previous_exchanges"], self.previous, strict=True
        ):
            self.assertEqual(old["accepted"], "1")
            self.assertEqual(row["guest_lower_ns"], int(old["lo_ns"]))
            lower = row["guest_receive_minus_later_host_ns"] + row["guest_lower_ns"]
            self.assertEqual(lower, row["utc_ahead_of_later_host_at_least_ns"])
            bounds.append(lower)
        self.assertEqual(max(bounds), 17_669_334_089)

    def test_previous_transport_not_a_local_ntp_sample(self):
        outside = []
        budgets = []
        for row, old in zip(
            self.data["previous_exchanges"], self.previous, strict=True
        ):
            self.assertEqual(row["bridge_inner_ns"], int(old["bridge_ns"]))
            self.assertEqual(row["guest_rtt_ns"], int(old["rtt_ns"]))
            self.assertEqual(row["external_uncertainty_ns"], int(old["uncertainty_ns"]))
            outside.append(row["guest_rtt_ns"] - row["bridge_inner_ns"])
            budgets.append(250_000_000 - row["external_uncertainty_ns"])
        self.assertEqual(outside, [234553, 217182])
        self.assertEqual(budgets, [34682288, 82925283])
