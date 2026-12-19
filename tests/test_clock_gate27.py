"""Only synthetic inputs."""

import unittest

from tests.test_clock_demand25 import point
from tools.clock_gate27 import objections, summary


class GateTests(unittest.TestCase):
    def test_require_complete(self):
        row = {
            "active": 0,
            "queued": 0,
            "unknown": 0,
            "clients": 0,
            "frozen": 0,
            "busy": False,
            "paused": False,
            "complete": True,
            "populated": True,
            "same_group": True,
            "freeze_requested": False,
            "tcp_drained": True,
        }
        self.assertEqual(objections(row), [])
        for name, value in row.items():
            smaller = row.copy()
            del smaller[name]
            self.assertEqual(objections(smaller), [name])
            for bad in (None, not value, int(value) if type(value) is bool else False):
                self.assertEqual(objections({**row, name: bad}), [name])

    def test_counterexamples(self):
        old = {
            "active": 0,
            "queued": 1,
            "unknown": 0,
            "clients": 1,
            "frozen": 0,
            "busy": False,
            "paused": False,
        }
        self.assertEqual(objections(old)[:2], ["queued", "clients"])
        self.assertIn("complete", objections(old))
        self.assertIn("unknown", objections({**old, "unknown": 4}))

    def test_zero_unknown_can_coincide_with_new_work(self):
        rows = [point(0), point(10, active=1), point(20), point(30)]
        for row in rows[::2]:
            row["m"]["unknown_count"] = 4
        stats = summary(rows)
        self.assertEqual(stats["positive_to_zero"], 2)
        self.assertEqual(stats["zero_gate_and_engine_at_fall"], 1)
        self.assertEqual(stats["engine_zero_with_unknown"], 2)

    def test_no_fall_across_generation_gap_or_bad_sample(self):
        before = point(0)
        before["m"]["unknown_count"] = 1
        replaced = point(10)
        replaced["m"]["runtime_generation"] += 1
        for tail in ([replaced], [point(20)], [{}, point(10)]):
            self.assertEqual(summary([before, *tail])["positive_to_zero"], 0)

    def test_missing_data(self):
        r = summary([{}, {"bad": True}])
        self.assertEqual(r["unusable"], 2)
        self.assertEqual(r["positive_to_zero"], 0)
