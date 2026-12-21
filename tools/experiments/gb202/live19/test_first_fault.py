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

    def test_accept32_late_memory_read_preserves_first_stop(self):
        # Replay the two observations of one cycle, without a driver or sleeps.
        r = FirstFault()
        common = dict(phase="retiring", action="sample", samples=81,
                      limit_ns=250_000_000, worker_gpu=0)
        api = "nvmlDeviceGetMemoryInfo"
        r.record("stale or inactive sampler", **common, finished=0,
                 age_ns=256_816_698, cycle_ns=197_332_974,
                 current_gpu=0, current_api=api, current_ns=197_097_964)
        stopped = self.read(r)
        first = stopped["first"]
        self.assertGreater(first["age_ns"], first["limit_ns"])
        self.assertLess(first["current_ns"], first["limit_ns"])
        r.record("slow NVML", **common, finished=1, age_ns=341_672_792,
                 cycle_ns=281_961_332, gap_ns=281_961_332, max_gpu=0,
                 max_api=api, max_ns=267_968_927, max_cpu_ns=280_364)
        final = self.read(r)
        self.assertEqual(stopped["later"], [])
        self.assertEqual(final["first"], first)
        late, = final["later"]
        self.assertEqual((late["code"], late["max_api"], late["max_gpu"]),
                         ("slow NVML", first["current_api"], first["current_gpu"]))
        self.assertEqual(late["max_ns"] - late["limit_ns"], 17_968_927)
        self.assertLessEqual(late["max_ns"], late["cycle_ns"])

    def test_memory7_records_v2_while_pending_and_after_return(self):
        r = FirstFault()
        api = "nvmlDeviceGetMemoryInfo_v2"
        r.record("stale or inactive sampler", "retiring", current_api=api, current_gpu=0)
        r.record("slow NVML", "retiring", max_api=api, max_gpu=0)
        data = self.read(r)
        first, late = data["first"], data["later"][0]
        self.assertEqual((first["current_api"], first["current_gpu"]), (api, 0))
        self.assertEqual((late["max_api"], late["max_gpu"]), (api, 0))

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
