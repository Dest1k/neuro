# SPDX-License-Identifier: MIT
"""Observe an early refusal without claiming a completed controlled window."""
from pathlib import Path
import runpy
import unittest

timing = runpy.run_path(str(Path(__file__).with_name("settle.py")))
state = {}
exec(timing["_PREDICATE"],state)
early = state["aborted_before_verifier"]


class Early(unittest.TestCase):
    def setUp(self):
        self.open = {"origin", "start", "startup", "budget", "opened", "released"}

    def test_refusal_preceding_watch(self):
        self.assertTrue(early(self.open | {"failure","ended"}))
        for missing in self.open:
            self.assertFalse(early(self.open - {missing}))

    def test_unsettled_watch(self):
        for name in ("watch-ready","rescue-start","rescue-end"):
            self.assertFalse(early(self.open | {name}))
        self.assertTrue(early(self.open | {"watch-ready","armed","rescue-start","rescue-end"}))

    def test_no_reclassification(self):
        for name in ("intent","marker-owned","marker-installed","marker","entry",
                     "verifier-ready","verify-failed","result","answer-ready","halt",
                     "committed","back","cut","new-record"):
            self.assertFalse(early(self.open | {name}), name)

    def test_deadlines(self):
        t=timing
        last_report=t['ARM']+t['REPORT']
        self.assertLess(last_report,t['OBSERVE'])
        self.assertLess(t['OBSERVE']+t['QUIET'],t['TRANSPORT'])
        self.assertLess(t['TRANSPORT']+t['AUDIT']+t['CLEAN'],t['FINAL']-16)
        self.assertLess(t['FINAL'],t['FINISH'])


if __name__=="__main__":
    unittest.main()
