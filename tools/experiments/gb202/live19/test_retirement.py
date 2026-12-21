"""Offline concurrency and fault evidence for the four-card retirement reader."""
from pathlib import Path
import sys
import threading
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from retirement import Cycle, Readers

TEMP = "nvmlDeviceGetTemperature"


class Tests(unittest.TestCase):
    def test_overlap_and_generation(self):
        barrier = threading.Barrier(4, timeout=1)
        threads = [set() for _ in range(4)]

        def read(i, poll):
            threads[i].add(threading.get_ident())
            poll.call(TEMP, i, barrier.wait, ())
            return i, poll.action

        readers = Readers(read)
        self.addCleanup(readers.close)
        for action in ("retiring", "sample", "held"):
            c = Cycle(action, time.monotonic_ns())
            self.assertEqual(readers.collect(c), [(i, action) for i in range(4)])
            c.finish(time.monotonic_ns())
            self.assertEqual([p.snapshot()["worker_gpu"] for p in c.polls], list(range(4)))
            with self.assertRaises(RuntimeError):
                readers.collect(c)
        self.assertEqual(len(set.union(*threads)), 4)
        self.assertTrue(all(len(x) == 1 for x in threads))

    def test_observer_does_not_wait(self):
        started, release = threading.Event(), threading.Event()

        def hang():
            started.set()
            if not release.wait(2):
                raise AssertionError("independent read stalled")

        def read(i, poll):
            if i == 2:
                poll.call(TEMP, i, hang, ())
            return i

        readers = Readers(read)
        c = Cycle("held", time.monotonic_ns())
        results = []
        sampler = threading.Thread(target=lambda: results.extend(readers.collect(c)))
        sampler.start()
        try:
            self.assertTrue(started.wait(1))
            s = c.snapshot()
            self.assertEqual((s["current_gpu"], s["current_api"], s["finished"]), (2, TEMP, 0))
            self.assertTrue(sampler.is_alive())
            self.assertEqual(results, [])
        finally:
            release.set()
            sampler.join(2)
            readers.close()
        self.assertEqual(results, list(range(4)))
        self.assertFalse(any(t.is_alive() for t in readers.threads))

    def test_failure_is_terminal(self):
        def read(i, poll):
            if i == 1:
                raise RuntimeError("probe failed")
            return i

        readers = Readers(read)
        try:
            with self.assertRaisesRegex(RuntimeError, "probe failed"):
                readers.collect(Cycle("sample", time.monotonic_ns()))
        finally:
            readers.close()
        self.assertFalse(any(t.is_alive() for t in readers.threads))


if __name__ == "__main__":
    unittest.main()
