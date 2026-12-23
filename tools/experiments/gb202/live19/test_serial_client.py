"""A transport stub for the record boundary, without service access."""
from hashlib import sha256
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "isolate64")]
from control_witness import CohortPlan
from serial_client import serial_request
from test_cohort80 import make_plan, report


class SerialClient(unittest.TestCase):
    def setUp(self):
        self.plan = CohortPlan(make_plan(2))
        self.entries = list(self.plan.entries.values())
        self.records = {}
        self.calls = []

    def record(self, name, **fields):
        self.assertNotIn(name, self.records)
        self.records[name] = fields

    def call(self, position, mode="ok", *, body=None, log=None):
        entry = self.entries[position - 1]
        if body is None:
            body = f"body-{position - 1}".encode()

        def transport(sock, headers, data, rid, until, deadline, authorize,
                      protect, record, still):
            self.calls.append(rid)
            self.assertEqual(sha256(data).hexdigest(), entry["body_sha256"])
            if mode == "no-result":
                raise TimeoutError
            if mode == "fault":
                record("client-fault", report={"error": "stream_id"})
                raise RuntimeError("client failed")
            row = report(entry, 100)
            if mode == "foreign":
                row["rid"] = self.entries[0]["rid"]
            if mode != "missing":
                record("client-exited", report=row, code=1 if mode == "bad-exit" else 0)
            return row

        return serial_request(transport, None, b"", body, entry["rid"], 1, 2, None,
                              None, log or self.record, None, plan=self.plan, position=position)

    def test_two_receipts(self):
        for i in (1, 2):
            row = self.call(i)
            saved = self.records[f"client-{i}-exited"]
            self.assertEqual((row, row["rid"]), (saved["report"], saved["rid"]))
        self.assertEqual(self.calls, list(self.plan.entries))

    def test_second_failure_preserves_first(self):
        for mode, error in (("no-result", TimeoutError), ("fault", RuntimeError),
                            ("foreign", ValueError), ("bad-exit", ValueError),
                            ("missing", ValueError)):
            with self.subTest(mode=mode):
                self.records.clear()
                self.calls.clear()
                first = self.call(1)
                with self.assertRaises(error):
                    self.call(2, mode)
                suffix = "fault" if mode == "fault" else "unknown"
                self.assertEqual(list(self.records), ["client-1-exited", "client-2-" + suffix])
                self.assertEqual(self.records["client-1-exited"]["report"], first)
                self.assertEqual(self.calls, list(self.plan.entries))

    def test_uncertain_record_is_never_rewritten(self):
        def interrupted(name, **fields):
            self.record(name, **fields)
            raise OSError("status unknown")

        with self.assertRaises(OSError):
            self.call(1, log=interrupted)
        self.assertEqual(list(self.records), ["client-1-exited"])
        self.assertEqual(len(self.calls), 1)

    def test_wire_mismatch_does_not_dispatch(self):
        for index in (2, True):
            with self.assertRaises(ValueError):
                self.call(index, body=b"body-0")
        self.assertFalse(self.calls or self.records)


if __name__ == "__main__":
    unittest.main()
