"""ACCEPT33. CPU-only regression for attribution across four parallel readers."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from first_fault import Fault, FirstFault
from retirement import Cycle
from window_budget import ARCHIVE
from test_account68 import Feed, PID, GEN, Phases

API = "nvmlDeviceGetMemoryInfo_v2"
LIMIT = 250_000_000


class Reader:
    """Supply synthetic peer snapshots alongside the reported extrema."""
    def __init__(self, gpu, wall, *, live=None, peak=None):
        self.row = dict(worker_gpu=gpu, wall_ns=wall, finished=int(live is None))
        if live is not None:
            self.row.update(current_api=API, current_gpu=gpu, current_ns=live)
        if peak is not None:
            duration, cpu = peak
            self.row.update(max_api=API, max_gpu=gpu, max_ns=duration, max_cpu_ns=cpu)

    def snapshot(self):
        return self.row.copy()


class Acceptance33(unittest.TestCase):
    def evidence(self, faults):
        with self.assertRaises(Fault) as ctx:
            faults.check()
        return ctx.exception.mismatch

    def test_outstanding_call_peak_call_and_worker_are_distinct(self):
        cycle = Cycle("sample", 0)
        # Only the selected live call and final extrema come from the trace.
        # Unknown timings of the other readers are illustrative.
        cycle.polls[:] = [
            Reader(0, 195_309_195, live=195_278_740),
            Reader(1, 150_000_000, peak=(130_000_000, 100_000)),
            Reader(2, 195_400_000, live=184_000_000),
            Reader(3, 195_500_000, live=180_000_000),
        ]
        with patch("retirement.monotonic_ns", return_value=195_529_832):
            live = cycle.snapshot()
        self.assertEqual((live["current_gpu"], live["worker_gpu"]), (0, 0))
        self.assertLess(live["current_ns"], LIMIT)
        faults = FirstFault()
        age = 256_296_661
        self.assertGreater(age, LIMIT)
        faults.record("stale or inactive sampler", "retiring", samples=30,
                      age_ns=age, limit_ns=LIMIT, **live)
        stopped = self.evidence(faults)
        self.assertEqual(stopped["later"], [])

        cycle.polls[0] = Reader(0, 260_000_000, peak=(240_000_000, 220_000))
        cycle.polls[2] = Reader(2, 302_000_000, peak=(289_178_099, 265_770))
        cycle.polls[3] = Reader(3, 303_433_125, peak=(258_000_000, 190_000))
        cycle.finish(303_899_845)
        late = cycle.snapshot()
        self.assertNotIn("current_gpu", late)
        self.assertGreater(late["max_ns"], LIMIT)
        self.assertEqual(late["cycle_ns"], 303_899_845)
        faults.record("slow NVML", "retiring", samples=30, gap_ns=late["cycle_ns"],
                      age_ns=364_904_533, limit_ns=LIMIT, **late)
        final = self.evidence(faults)
        self.assertEqual(final["first"], stopped["first"])
        self.assertEqual(final["first"]["current_api"], API)
        self.assertEqual(stopped["later"], [])
        row, = final["later"]
        self.assertEqual((row["worker_gpu"], row["wall_ns"]), (3, 303_433_125))
        self.assertEqual((row["max_gpu"], row["max_api"]), (2, API))
        self.assertEqual((row["max_ns"], row["max_cpu_ns"]), (289_178_099, 265_770))
        # Both intervals lie inside this cycle. GPU0 was still in its call.
        overlap_floor = final["first"]["current_ns"] + row["max_ns"] - row["cycle_ns"]
        self.assertEqual(overlap_floor, 180_556_994)

    def test_idle_abort_then_two_health_checks(self):
        feed = Feed()
        gateway = feed.admission
        gateway.revision = 12
        gateway.admitted, gateway.completed, gateway.unknown = 1515, 1501, 14
        phases = Phases(PID, GEN, feed, window=ARCHIVE, prepared=feed())
        self.assertEqual(feed.close(phases), "idle")
        self.assertEqual(gateway.decide(lambda: (feed.interval, b"503")), (None, b"503"))
        self.assertEqual(phases.step(), "idle")
        feed.interval = None
        before, _, _ = feed()
        self.assertEqual((before["admitted"], before["completed"]), (1515, 1501))
        for _ in range(2):
            gateway.finish(feed.request(), True)
        row, _, _ = feed()
        self.assertEqual((row["revision"], row["admitted"], row["completed"],
                          row["active"], row["unknown"]), (14, 1517, 1503, 0, 14))


if __name__ == "__main__":
    unittest.main()
