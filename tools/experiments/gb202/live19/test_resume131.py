# SPDX-License-Identifier: MIT
"""RequestGate and four real nonblocking pipes. No client or GPU."""
from contextlib import ExitStack
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here), str(here.parents[2])]
import inference_control as ic
from fanout import publish
from fresh128 import FRESH26_NS, RANKS, Fresh128Observation
from resume131 import Resume


def idle():
    return SimpleNamespace(running=0, waiting=0, prefill=False, decoding=False,
                           ttft_ms=None, itl_ms=None, kv_fraction=.3)


class Window:
    def __init__(self):
        self.stack = ExitStack()
        self.pipes = {key: self.stack.enter_context(ic.InferencePipe().owned()) for key in RANKS}
        self.frames = []
        self.now = 1_000_000_000
        self.closes = 0
        self.ready = RANKS
        self.valid = True
        self.ttl = 200_000_000
        self.gate = ic.RequestGate(self.send, ic.Policy(), clock=self.clock)
        tickets = self.gate.arrive(2)
        for ticket in tickets:
            self.gate.payload(ticket)
        self.gate.end_group(tickets)
        sample = Fresh128Observation(self.now, True, True, True, RANKS)
        self.resume = Resume(self.gate, (self.gate._epoch, self.gate._revision),
                             sample, lambda: self.ready, lambda: self.valid)

    def clock(self):
        return self.now

    def close(self):
        self.closes += 1
        self.stack.close()

    def send(self, decision, epoch, sample):
        if not self.gate._lock.locked():
            raise AssertionError("unlocked publication")
        args = self.pipes, decision, epoch, self.now, self.now + self.ttl, self.clock, self.close
        if decision.permille:
            frame = self.resume.send(self.frames[-1], *args)
        else:
            frame = publish(RANKS, *args)
        self.frames.append(frame)

    def drive(self):
        return self.gate.observe(idle, confirmed_idle=True).permille


class FourPipes(unittest.TestCase):
    def window(self):
        w = Window()
        self.addCleanup(w.stack.close)
        return w

    def test_renewals_and_next_arrival(self):
        w = self.window()
        w.now += FRESH26_NS - 1
        for _ in range(6):
            self.assertEqual(w.drive(), 1000)
            w.now += 45_000_000
        w.gate.arrive()
        self.assertEqual([frame["duty"] for frame in w.frames],
                         [[0]*4] + [[1000]*4]*6 + [[0]*4])
        self.assertEqual(w.closes, 0)
        self.assertFalse(w.gate.failed)

    def test_spent_does_not_authorize_another_group(self):
        w = self.window()
        self.assertEqual(w.drive(), 1000)
        tickets = w.gate.arrive()
        w.gate.payload(tickets[0])
        w.gate.end_group(tickets)
        self.assertEqual(w.drive(), 0)
        self.assertTrue(w.gate.failed)
        self.assertEqual(w.closes, 1)

    def test_age_or_old_grant(self):
        for fault in ("age", "old", "clock", "absent", "undelivered", "replaced"):
            with self.subTest(fault=fault):
                w = self.window()
                if fault == "age":
                    w.now += FRESH26_NS
                if fault == "old":
                    w.frames[-1]["duty"][2] = 1000
                if fault == "replaced":
                    w.frames[-1]["sequences"]["2"] -= 1
                if fault == "clock":
                    w.now -= 1
                if fault == "absent":
                    w.ready = RANKS[:-1]
                if fault == "undelivered":
                    w.valid = False
                self.assertEqual(w.drive(), 0)
                self.assertTrue(w.gate.failed)
                self.assertEqual(w.closes, 1)
                self.assertEqual([p.sequence for p in w.pipes.values()], [2]*4)

    def test_fault_after_preparation_before_each_write(self):
        for pos in range(4):
            for fault in ("age", "revision", "pid", "invalid", "ttl", "backwards"):
                with self.subTest(pos=pos, fault=fault):
                    w = self.window()
                    w.ttl = 11 if fault == "ttl" else 200_000_000
                    frame = ic._nif1_frame
                    calls = []
                    def prepare(*args):
                        data = frame(*args)
                        if len(calls) == pos:
                            if fault == "revision":
                                w.gate._revision += 1
                            if fault == "age":
                                w.now += FRESH26_NS
                            if fault == "backwards":
                                w.now -= 1
                            if fault == "ttl":
                                w.now += 11
                            if fault == "pid":
                                w.ready = RANKS[:-1]
                            if fault == "invalid":
                                w.valid = False
                        calls.append(1)
                        return data
                    with patch.object(ic, "_nif1_frame", prepare):
                        self.assertEqual(w.drive(), 0)
                    self.assertTrue(w.gate.failed)
                    self.assertEqual(len(calls), pos+1)
                    self.assertEqual([p.sequence for p in w.pipes.values()],
                                     [3]*pos + [2]*(4-pos))
                    self.assertFalse(any(p.active for p in w.pipes.values()))
                    self.assertEqual(w.closes, 1)
                    self.assertIsNone(w.resume.last)

    def test_late_write_never_certifies_the_group(self):
        w = self.window()
        write = ic.os.write
        count = []
        def delayed(*args):
            n = write(*args)
            count.append(n)
            if len(count) == 4:
                w.now += FRESH26_NS
            return n
        with patch.object(ic.os, "write", delayed):
            self.assertEqual(w.drive(), 0)
        self.assertEqual(len(count), 4)
        self.assertEqual(w.closes, 1)
        self.assertTrue(w.gate.failed)
        self.assertEqual(len(w.frames), 1)
        self.assertIsNone(w.resume.last)


if __name__ == "__main__":
    unittest.main()
