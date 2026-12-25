# SPDX-License-Identifier: MIT
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import reader504
from test_reader484 import (Sequence, simulate, snapshot_packet, details_packet)


class SliceTests(unittest.TestCase):
    def setUp(self):
        self.reader = types.ModuleType("reader504")
        exec(compile(reader504.build(), "reader359.py", "exec"), self.reader.__dict__)

    def test_expiry_includes_wall_age(self):
        with patch("time.time_ns", return_value=80_000):
            report = simulate([[snapshot_packet(7, iteration_wall_ns=60_000)]], module=self.reader)
        self.assertEqual(report["schema"], "reader504.v1")
        self.assertEqual(report["first_received_ns"], 9900)
        self.assertEqual(report["last_expiry_ns"], 9900 + Sequence.ttl_ns - 20_000)
        self.assertEqual(report["last_indexed_expiry_ns"], report["last_expiry_ns"])

    def test_empty_update_cannot_extend_iteration(self):
        empty = types.SimpleNamespace(kind="empty:no_details", source_time_ns=600, stats={})
        report = simulate([[snapshot_packet(5), details_packet(6), empty]], module=self.reader)
        self.assertEqual((report["first_iteration"], report["last_iteration"]), (5, 6))
        self.assertEqual(report["last_indexed_expiry_ns"], 6 + Sequence.ttl_ns)
        self.assertEqual(report["last_expiry_ns"], 500 + Sequence.ttl_ns)
        self.assertEqual(report["state"], "HOLD")

    def test_empty_and_failure(self):
        for events in ([], ["integrity"]):
            report = simulate(events, module=self.reader)
            for name in ("first_received_ns", "last_indexed_expiry_ns", "last_expiry_ns",
                         "first_iteration", "last_iteration"):
                self.assertIsNone(report[name])


if __name__ == "__main__":
    unittest.main()
