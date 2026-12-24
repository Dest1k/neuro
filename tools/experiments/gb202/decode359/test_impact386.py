# SPDX-License-Identifier: MIT
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import impact386 as impact
from test_replay380 import report


def leg(mode, *, run=None, signature="recipe", verified=True, order=None, **changes):
    slots = [mode + "-left", mode + "-right"]
    events = []
    for i, rid in enumerate(slots):
        r = report(rid, 1 - i)
        r.update(http_status=200, error=None, finish_ns=14 - i,
                 profile_sha256=impact.PROFILE, content_sha256=impact.CONTENT)
        if i == 0:
            r.update(changes)
        events.append(dict(code=0, rid=rid, report=r))
    return impact.capture(events, mode=mode, run=run or mode, signature=signature,
                          verified=verified, order=order or slots)


class Impact(unittest.TestCase):
    def setUp(self):
        self.compare = impact.baseline(leg("C"))

    def test_equal_with_reversed_arrivals(self):
        result = self.compare(leg("observer"))
        self.assertEqual(result["state"], "HOLD")
        self.assertTrue(result["pilot_within_bounds"])
        self.assertIsNone(result["tail_acceptance"])
        self.assertEqual(result["streams"][0]["ttfc_ns"]["clean"], 3)
        self.assertEqual(result["streams"][1]["full_ns"]["percent"], 0)
        self.assertEqual(result["spacing_ns"]["clean"]["sent_delta_ns"], -1)
        self.assertNotIn("-left", json.dumps(result))

    def test_last_delivery_counts(self):
        result = self.compare(leg("observer", finish_ns=16))
        self.assertFalse(result["pilot_within_bounds"])
        self.assertEqual(result["streams"][0]["full_ns"]["delta"], 2)
        self.assertEqual(result["streams"][0]["worst_gap_ns"]["delta"], 0)
        self.assertIn("C/cohort_tps", result["failures"])
        self.assertIn("C/0/delivered_tps", result["failures"])

    def test_incomplete_or_unmatched(self):
        for kwargs in (dict(verified=False), dict(http_status=503), dict(error="timeout"),
                       dict(content_sha256="changed"), dict(profile_sha256="other"),
                       dict(finish_ns=13), dict(reasoning_tokens=1), dict(signature="other"),
                       dict(order=["observer-right", "observer-left"]), dict(run="C")):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.compare(leg("observer", **kwargs))
        with self.assertRaises(ValueError):
            leg("HOLD")


if __name__ == "__main__":
    unittest.main()
