"""Exercise split sampling with no device, network or local configuration."""
from pathlib import Path
import sys
import threading
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from first_fault import Fault, FirstFault
from retirement import Cycle, Readers, SLOTS


def call(poll, slot, fn=int):
    return poll.call("nvmlDeviceGet" + SLOTS[slot], poll.gpu, fn, ())


class Split(unittest.TestCase):
    def test_same_sample(self):
        barrier = threading.Barrier(8, timeout=1)

        def card(i, poll):
            call(poll, 1, barrier.wait)
            for slot in range(2, 6):
                call(poll, slot)
            if i == 0:
                call(poll, 6)
            return (i, poll.action), i == 0

        def memory(i, poll):
            call(poll, 0, barrier.wait)
            return 5000+i

        readers = Readers(card, memory)
        self.addCleanup(readers.close)
        for action in ("retiring", "sample", "held"):
            c = Cycle(action, time.monotonic_ns())
            result = readers.collect(c)
            c.finish(time.monotonic_ns())
            self.assertEqual(result, [((5000+i, i, action), i == 0) for i in range(4)])
            lo, *pairs = c.snapshot()["intervals"]
            self.assertEqual(lo, c.lo)
            self.assertEqual(len(pairs), 25)
            self.assertTrue(all(0 <= a <= b <= c.end-lo for a, b in pairs))
            initial = [pair for i, pair in enumerate(pairs[:24]) if i % 6 < 2]
            self.assertLess(max(a for a, _ in initial), min(b for _, b in initial))
            with self.assertRaises(RuntimeError):
                readers.collect(c)

    def test_abort(self):
        mem, temp, release = threading.Event(), threading.Event(), threading.Event()
        forbidden, result = [], []

        def stall(event):
            event.set()
            if not release.wait(2):
                raise AssertionError("independent read stalled")

        def card(i, poll):
            if i == 0:
                call(poll, 1, lambda: stall(temp))
                call(poll, 2, lambda: forbidden.append(i))
            return (i,), 0

        def memory(i, poll):
            if i == 0:
                call(poll, 0, lambda: stall(mem))
            return i

        readers = Readers(card, memory)
        c = Cycle("sample", time.monotonic_ns())
        failures = FirstFault()
        sampler = threading.Thread(target=lambda: result.append(readers.collect(c)))
        sampler.start()
        try:
            self.assertTrue(mem.wait(1) and temp.wait(1))
            c.abort()
            failures.record("stale or inactive sampler", "retiring", **c.snapshot())
            self.assertTrue(sampler.is_alive())
        finally:
            release.set()
            sampler.join(2)
            readers.close()
        self.assertEqual(result, [None])
        self.assertEqual(forbidden, [])
        c.finish(time.monotonic_ns())
        failures.record("retirement finished", "retiring", **c.snapshot())
        with self.assertRaises(Fault) as ctx:
            failures.check()
        first = ctx.exception.mismatch["first"]["intervals"]
        last = ctx.exception.mismatch["later"][0]["intervals"]
        self.assertEqual(first[0], last[0])
        for a, b in zip(first[1:3], last[1:3]):
            self.assertEqual(a, (b[0], -1))
            self.assertTrue(0 <= b[0] <= b[1])
        self.assertEqual(first[3], (-1, -1))
        self.assertEqual(last[3], (-1, -1))

    def test_incomplete(self):
        readers = Readers(lambda i, p: ((i,), 0), lambda i, p: i)
        self.addCleanup(readers.close)
        with self.assertRaisesRegex(RuntimeError, "incomplete telemetry"):
            readers.collect(Cycle("held", time.monotonic_ns()))

    def test_whitelist(self):
        for bad in ((-1, 0), (False, 1), (10, 9), (0, 2**63), [0, 1], "extra"):
            faults = FirstFault()
            faults.record("slow NVML", "retiring", intervals=(0, bad) + ((0, 1),)*24)
            with self.assertRaises(Fault) as ctx:
                faults.check()
            self.assertNotIn("intervals", ctx.exception.mismatch["first"])


if __name__ == "__main__":
    unittest.main()
