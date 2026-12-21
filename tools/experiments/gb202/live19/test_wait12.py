"""CPU fixtures for the scheduler accounting added to split retirement."""
import json
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import retirement as rt
from first_fault import Fault, FirstFault
from scheduler_wait import attribute


class Wait(unittest.TestCase):
    def setUp(self):
        self.cycle = rt.Cycle("sample", time.monotonic_ns())
        self.cycle.polls = [None] * 8
        self.poll = rt._Poll("sample", self.cycle.lo, 2)
        self.poll.cycle = self.cycle
        self.poll.fd = 42

    def call(self, fn=int, op=0):
        self.poll.call("nvmlDeviceGet" + rt.SLOTS[op], 2, fn, ())

    def test_slots_and_counter_units(self):
        with patch.object(rt.os, "pread", side_effect=[b"12 123 1", b"33 200 3"] * 2) as read:
            self.call()
            self.call(op=1)
            self.call(op=5)
        self.assertEqual(read.call_count, 4)
        self.assertEqual([x and x[1] for x in self.cycle.waits],
                         [None]*4 + [77, 77] + [None]*2)
        self.assertEqual([r["slot"] for r in attribute(self.cycle.snapshot())],
                         [0, 5, 6, 11, 12, 17, 18, 23])

    def test_absence_regression_and_flat_zero(self):
        for a, b in ((b"bad", b"1 5 1"), (OSError(), OSError()),
                     (b"1 8 1", b"2 7 2"), (b"0 0 0", b"0 0 0")):
            self.setUp()
            with patch.object(rt.os, "pread", side_effect=[a, b]):
                self.call()
            item = attribute(self.cycle.snapshot())[4]
            self.assertIsNone(item["wait_ns"])
            self.assertIsNone(item["residual_ns"])
            self.assertIsNotNone(item["cpu_ns"])

    def test_accounting_delay_is_outside_driver_call(self):
        def probe(fd):
            if self.cycle.calls[12][1] == -1:
                return 1
            state = self.poll.snapshot()
            self.assertNotIn("current_api", state)
            self.assertEqual(state["max_gpu"], 2)
            self.assertIsNone(self.cycle.waits[4])
            return 2

        with patch.object(rt, "_wait", side_effect=probe):
            self.call()
        self.assertEqual(self.cycle.waits[4][1], 1)

    def test_zero_delta_survives_fault_record_and_json(self):
        readings = [b"1 42 1", b"2 42 2", b"3 0 1", b"4 0 1"]
        with patch.object(rt.os, "pread", side_effect=readings):
            self.call()
            self.call(op=5)
        log = FirstFault()
        log.record("slow NVML", "retiring", **self.cycle.snapshot())
        with self.assertRaises(Fault) as caught:
            log.check()
        saved = json.loads(json.dumps(caught.exception.mismatch["first"]))
        rows = attribute(saved)
        self.assertEqual(rows[4]["wait_ns"], 0)
        self.assertEqual(rows[4]["residual_ns"], rows[4]["wall_ns"] - rows[4]["cpu_ns"])
        self.assertIsNone(rows[5]["wait_ns"])
        self.assertIsNone(rows[5]["residual_ns"])
        self.assertIsNotNone(rows[5]["wall_ns"])
        self.assertIsNone(rows[0]["wall_ns"])

    def test_late_data_do_not_replace_first(self):
        log = FirstFault()

        def fail():
            self.cycle.abort()
            log.record("stale or inactive sampler", "retiring", **self.cycle.snapshot())

        with patch.object(rt.os, "pread", side_effect=[b"1 12 1", b"7 15 2"]):
            self.call(fail)
        log.record("slow NVML", "retiring", **self.cycle.snapshot())
        with self.assertRaises(Fault) as caught:
            log.check()
        report = caught.exception.mismatch
        self.assertEqual(report["first"]["code"], "stale or inactive sampler")
        self.assertIsNone(report["first"]["waits"][4])
        self.assertEqual(report["later"][0]["waits"][4][1], 3)
        with self.assertRaises(rt.Cancelled):
            self.call(op=5)

    def test_reject_unbound_and_invalid(self):
        for value in ((1, 2, 1), (False, 1, 0), (1, -2, 0), (1, 2, 2**63)):
            snapshot = self.cycle.snapshot()
            snapshot["waits"] = (value,) + (None,) * 7
            log = FirstFault()
            log.record("slow NVML", "retiring", **snapshot)
            with self.assertRaises(Fault) as caught:
                log.check()
            self.assertNotIn("waits", caught.exception.mismatch["first"])
            with self.assertRaises(ValueError):
                attribute(snapshot)

    def test_history_and_signed_residual(self):
        self.cycle.calls[0] = (5, 45)
        self.assertIsNone(attribute(dict(intervals=self.cycle.intervals()))[0]["wait_ns"])
        self.cycle.waits[0] = (14, 30, 11)
        row = attribute(self.cycle.snapshot())[0]
        self.assertEqual(row["residual_ns"], -4)
        self.assertEqual(row["bracket_extra_ns"], 11)


if __name__ == "__main__":
    unittest.main()
