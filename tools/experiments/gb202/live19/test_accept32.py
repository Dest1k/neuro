"""ACCEPT32. Replay the two telemetry observations and the cutover on CPU."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from first_fault import Fault, FirstFault
from retirement import Cycle, _Poll
from window_budget import ARCHIVE
from test_account68 import Feed, PID, GEN, Phases

LIMIT = 250_000_000
AGE = 256_816_698
LIVE_CYCLE = 197_332_974
LIVE_API = 197_097_964
API = "nvmlDeviceGetMemoryInfo"
CALL = 267_968_927
CYCLE = 281_961_332


class Retirement(unittest.TestCase):
    def evidence(self, faults):
        with self.assertRaises(Fault) as ctx:
            faults.check()
        return ctx.exception.mismatch

    def test_deadline_precedes_call_completion(self):
        # Cycle.snapshot reads the worker clock first, then the cycle clock.
        # Keep the measured durations and model 100 us between these reads.
        cycle_now = AGE + 100_000
        lo = cycle_now - LIVE_CYCLE
        start = AGE - LIVE_API
        cycle = Cycle("sample", lo)
        worker = cycle.polls[0] = _Poll("sample", start - 20_840, 0)
        worker.cpu = 0
        worker.state = (None, (API, 0, start, 18_553), None, 0, 0)
        faults = FirstFault()
        with patch("retirement.monotonic_ns", side_effect=(AGE, cycle_now)), \
                patch("retirement.clock_gettime_ns", return_value=42_306):
            live = cycle.snapshot()
        self.assertEqual(live["cycle_ns"], LIVE_CYCLE)
        self.assertEqual(live["wall_ns"], 197_118_804)
        self.assertEqual(live["current_ns"], LIVE_API)
        self.assertLess(live["current_ns"], LIMIT)
        self.assertGreater(AGE, LIMIT)
        faults.record("stale or inactive sampler", "retiring", samples=81,
                      age_ns=AGE, limit_ns=LIMIT, **live)
        at_stop = self.evidence(faults)
        self.assertEqual(at_stop["later"], [])

        # Complete the synthetic read after the decision. Worker time is
        # contained in cycle time and must never be added to it.
        worker.state = ((worker.lo + 281_805_567, 13_981_591), None,
                        (API, 0, CALL, 280_364), 281_626_448, 13_809_869)
        cycle.finish(lo + CYCLE)
        self.assertLessEqual(cycle.lo, worker.lo)
        self.assertLessEqual(start + CALL, worker.state[0][0])
        self.assertLessEqual(worker.state[0][0], cycle.end)
        self.assertLessEqual(cycle.end, 341_672_792)  # Age at the late report.
        late = cycle.snapshot()
        self.assertGreater(late["max_ns"], LIMIT)
        self.assertGreaterEqual(late["cycle_ns"], late["max_ns"])
        self.assertEqual(late["max_gpu"], live["current_gpu"])
        self.assertEqual(late["max_api"], live["current_api"])
        faults.record("slow NVML", "retiring", samples=81, gap_ns=CYCLE,
                      limit_ns=LIMIT, **late)
        final = self.evidence(faults)
        self.assertEqual(final["first"], at_stop["first"])
        self.assertEqual(final["later"][0]["max_ns"], CALL)
        self.assertEqual(final["later"][0]["cycle_ns"], CYCLE)
        self.assertEqual(at_stop["later"], [])

    def test_two_public_deliveries_no_control(self):
        feed = Feed()
        gateway = feed.admission
        gateway.revision = 10
        gateway.admitted, gateway.completed, gateway.unknown = 1500, 1486, 14
        tokens = [feed.request(), feed.request()]
        phases = Phases(PID, GEN, feed, window=ARCHIVE, prepared=feed())
        self.assertEqual(feed.close(phases), "draining")
        self.assertEqual(gateway.decide(lambda: (feed.interval, b"503")), (None, b"503"))
        for token, state in zip(tokens, ("draining", "idle")):
            gateway.finish(token, True)
            self.assertEqual(phases.step(), state)
        self.assertEqual(phases.last["completed"], 1488)
        self.assertEqual(phases.last["active"], 0)
        feed.interval = None
        for _ in range(2):
            gateway.finish(feed.request(), True)
        row, _, _ = feed()
        self.assertEqual(row["revision"], 12)
        self.assertEqual((row["admitted"], row["completed"], row["unknown"],
                          row["active"]), (1504, 1490, 14, 0))


if __name__ == "__main__":
    unittest.main()
