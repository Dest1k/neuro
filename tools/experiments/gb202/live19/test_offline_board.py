# SPDX-License-Identifier: MIT
"""CPU fixtures for the finite worker. No NVML, subprocess or live board."""
from pathlib import Path
import runpy
import socket
import sys
from threading import Lock
from time import monotonic_ns
from types import SimpleNamespace as Record
import unittest
from unittest.mock import Mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from offline_board import adapt_board
from rank_samples import bind_ranks, observe_ranks

ExitBarrier = runpy.run_path(str(HERE.parent / "bcexit7/observer.py"))["ExitBarrier"]
held_memory = runpy.run_path(str(HERE.parent / "buffer17/verify.py"))["held_memory"]


def need(condition, reason, **details):
    if not condition:
        raise RuntimeError(reason)


# The conversion operates on source. This fixture provides only its splice
# points and exercises the resulting methods with the real BCEXIT7 channel.
MODEL = '''
class _Worker:
    def __init__(self, t, b, until, check):
        self.trial, self.barrier, self.until = t, b, until
        self.state = dict(pid=None, observed=0, absent=False, retire_ns=None, released=False)

    def poll(self, pid, lo, hi, used):
        b, s, t, now = self.barrier, self.state, self.trial, monotonic_ns()
        b.before_sample()
        if b.pending or b.requested:
            _need(s["retire_ns"] is not None, "compute owner", gpu=0)
        if pid is not None:
            _need(pid == t.worker.pid and not s["absent"], "compute owner")
            t.observed += 1
            s.update(pid=pid, observed=t.observed)
        elif s["observed"]:
            _need(s["retire_ns"] is not None, "compute owner", gpu=0)
            s["absent"] = t.absent = True
        w, i, nv = self, 0, Record(used_by_pid=[{pid: used}])
        w.after(nv.used_by_pid[i], self._fresh)

    def _fresh(self):
        pass

    def after(self, memory, fresh):
        self.barrier.after_sample(self.trial, fresh, self.until, self.state["absent"])
        self.state["released"] = self.barrier.released


class Monitor:
    def _command(self, request):
        with self._record_lock:
            self._worker_command(*request)
        return True

    def _worker_command(self, command, *args):
        raise AssertionError

    def worker_states(self):
        pass
    delay = {"trial": .019}
'''


class OfflineBoard(unittest.TestCase):
    def setUp(self):
        ns = dict(_need=need, Record=Record, bind_ranks=bind_ranks, monotonic_ns=monotonic_ns)
        exec(adapt_board(MODEL), ns)
        self.m = ns["Monitor"]()
        self.m._trace, self.m._worker = Record(mode="trial"), None
        self.m._faults, self.m._fresh, self.m._record_lock = Mock(), Mock(), Lock()
        self.b = ExitBarrier()
        self.addCleanup(self.b.close)
        self.b.child.settimeout(.1)
        self.t = Record(uid=10, parent=Mock(pid=33, uid=10), worker=Mock(pid=44),
                        observed=0, absent=False, closed=False)

    def launch(self):
        def spawn():
            self.assertTrue(self.m._record_lock.locked())
            return self.t, self.b
        self.assertTrue(self.m.launch_worker(spawn, monotonic_ns()+10**9))
        self.w, = self.m._worker

    def sample(self, ms, pid=44, used=240):
        self.w.poll(pid, ms*10**6, (ms+1)*10**6, used)

    def reset(self):
        self.b.child.sendall(b"D")
        self.b.child.shutdown(socket.SHUT_WR)

    def test_empty_before_reset(self):
        self.launch()
        for ms in range(10, 340, 10):
            self.sample(ms)
        self.sample(340, None)
        with self.assertRaises(RuntimeError):
            self.m.worker_contexts()
        self.reset()
        self.sample(350, None)
        self.assertEqual(self.b.child.recv(2), b"E")
        rows = self.m.worker_contexts()
        self.assertEqual(len(rows), 35)
        opts = dict(pid=44, start_ns=1, end_ns=360*10**6, loaded=2, finished=335*10**6,
                    windows=dict(keep=(10*10**6, 160*10**6), release=(180*10**6, 330*10**6)),
                    total_bytes=1024)
        counts = held_memory(rows, **opts)
        self.assertEqual([v["count"] for v in counts.values()], [15, 15])
        with self.assertRaises(ValueError):
            held_memory(rows[:1]+rows[15:], **opts)

    def test_reset_before_empty(self):
        self.launch()
        self.sample(1)
        self.sample(2)
        self.reset()
        self.sample(3)
        self.assertFalse(self.b.released)
        self.sample(4, None)
        self.assertEqual(self.b.child.recv(2), b"E")

    def test_bad_launch(self):
        self.t.uid = 0
        with self.assertRaises(RuntimeError):
            self.launch()
        self.t.uid = 10
        self.launch()
        with self.assertRaises(RuntimeError):
            self.launch()
        self.assertLessEqual(self.m.delay["trial"], .019)

    def test_unproven_exit(self):
        self.launch()
        self.sample(1)
        self.reset()
        with self.assertRaises(RuntimeError):
            self.sample(2, None)
        self.assertFalse(self.b.released)

    def test_missing_memory_and_changed_owner(self):
        self.launch()
        with self.assertRaises(RuntimeError):
            self.sample(1, used=0)
        self.sample(2)
        self.t.worker.live.side_effect = RuntimeError("exited")
        with self.assertRaises(RuntimeError):
            self.sample(3, None)
        self.assertFalse(self.b.released)

    def test_other_gpu_busy(self):
        self.launch()
        cards = [[0, 0, 0, (i,)] for i in range(100, 104)]
        cards[2][3] += (44,)
        with self.assertRaises(RuntimeError):
            observe_ranks(self.m._worker, cards, (100, 101, 102, 103), 88, 1000)

    def test_unrecognized_source(self):
        with self.assertRaises(ValueError):
            adapt_board(MODEL.replace('b.pending', 'not b.pending'))


if __name__ == "__main__":
    unittest.main()
