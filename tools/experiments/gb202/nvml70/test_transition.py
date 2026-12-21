"""NVML70 deterministic retirement/held transition without a driver."""
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import board
import first_fault


class FakeNV:
    def __init__(self, _fail):
        self.poll = None
        self.calls = 0
        self.third_started = threading.Event()
        self.allow_return = threading.Event()

    def sample(self):
        self.calls += 1
        if self.calls == 3:
            self.third_started.set()
            if not self.allow_return.wait(.2):
                raise TimeoutError("fixture return was not released")
        cards = tuple(
            (4096, 75, 0, (201 + i,) if self.calls >= 3 else (101, 201 + i), 0, 0)
            for i in range(4)
        )
        return cards, 1000

    def close(self):
        pass


class TransitionTests(unittest.TestCase):
    def setUp(self):
        self.nv = FakeNV(None)
        self.monitor = board.Monitor(101, (201, 202, 203, 204)
        )
        self.addCleanup(self._close)

    def _close(self):
        self.nv.allow_return.set()
        if self.monitor._thread.ident is not None and self.monitor._thread.is_alive():
            self.monitor._commands.put("stop")
            self.monitor._thread.join(1)

    def start(self):
        with patch.object(board, "_NV", return_value=self.nv):
            self.monitor.start()

    def test_no_new_sample_between_retiring_and_held(self):
        self.start()
        self.monitor.retiring()
        time.sleep(.1)
        self.assertFalse(self.nv.third_started.is_set())
        timer = threading.Timer(.05, self.nv.allow_return.set)
        timer.start()
        try:
            self.monitor.held()
            stats = self.monitor.stop()
            self.assertTrue(stats["ok"])
            self.assertTrue(self.nv.third_started.is_set())
        finally:
            timer.cancel()
            self.nv.allow_return.set()

    def test_other_commands_are_rejected_before_new_sample(self):
        for command in ("begin", "retiring"):
            with self.subTest(command=command):
                self.setUp()
                self.start()
                self.monitor.retiring()
                with self.assertRaises(first_fault.Fault):
                    getattr(self.monitor, command)()
                self.assertFalse(self.nv.third_started.is_set())
                self._close()

    def test_transition_timeout_does_not_resume_sampling(self):
        self.start()
        self.monitor.retiring()
        time.sleep(.3)
        self.assertFalse(self.nv.third_started.is_set())
        with self.assertRaises(first_fault.Fault):
            self.monitor.check()


if __name__ == "__main__":
    unittest.main()
