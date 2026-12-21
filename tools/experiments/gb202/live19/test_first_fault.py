"""CPU-only tests for the LIVE19 telemetry fault record."""
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from first_fault import Fault, FirstFault


class Tests(unittest.TestCase):
    def read(self, recorder):
        with self.assertRaises(Fault) as ctx:
            recorder.check()
        return ctx.exception.mismatch

    def test_driver_close(self):
        r = FirstFault()
        r.check()
        r.record("nvmlDeviceGetTemperature", "retiring", gpu=2, rc=15)
        r.record("nvmlShutdown", "retiring", rc=9)
        result = self.read(r)
        self.assertEqual(result["first"], dict(phase="retiring", code="NVML",
                         api="nvmlDeviceGetTemperature", gpu=2, rc=15))
        self.assertEqual(result["later"][0]["api"], "nvmlShutdown")

    def test_privacy(self):
        r = FirstFault()
        r.record(RuntimeError("private"), "private", gpu=999, path="private", rc=True)
        self.assertEqual(self.read(r), dict(first=dict(phase="other", code="other"), later=[]))

    def test_timing(self):
        r = FirstFault()
        r.record(RuntimeError("telemetry gap"), "held", gap_ns=250000001, limit_ns=250000000)
        data = self.read(r)
        self.assertGreater(data["first"]["gap_ns"], data["first"]["limit_ns"])
        data["first"]["code"] = None
        self.assertEqual(self.read(r)["first"]["code"], "telemetry gap")

    def test_sticky(self):
        r = FirstFault()
        r.record("thermal", "stock", gpu=0)
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(lambda x: r.record("telemetry gap", "trial", age_ns=x), range(32)))
        record = self.read(r)
        self.assertEqual(len(record["later"]), 2)
        self.assertEqual(record["first"]["code"], "thermal")
        self.assertLess(len(json.dumps(record)), 600)


if __name__ == "__main__":
    unittest.main()
