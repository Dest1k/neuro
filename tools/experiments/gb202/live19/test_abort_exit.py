"""Linux CPU check of the LIVE19 abort path while delivery is outstanding.

Use the real process deadline, NIF1 writer and exit protocol. Simulate only
the application snapshots, reset, device observations and process witnesses.
An exit can finish before delivery. It cannot certify delivery or allow reuse.
"""
import os
from pathlib import Path
import select
import subprocess as sp
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "isolate64"),
                str(HERE.parent / "bcexit7"), str(HERE.parents[2])]
from window_budget import ARCHIVE
from control_witness import ControlWitness
from inference_control import Decision, InferencePipe
from observer import ExitBarrier

STUB = r"""
#include "lifetime.hpp"
#include <iostream>
#include <string>

int main(int argc, char **argv) {
    const int fd = live19::arm();
    for (int i = 1; i <= 3; ++i) {
        std::string magic;
        long long timestamp;
        int seq, duty, release;
        if (!(std::cin >> magic >> timestamp >> seq >> duty >> release)
            || magic != "NIF1" || timestamp <= 0 || seq != i || duty != 0
            || release != (i == 1)) return 8;
    }
    try {
        bc_exit::retire(fd, [] {});
    } catch (const std::runtime_error& exc) {
        return std::string(exc.what()) == "missing observer release" ? 9 : 10;
    }
    return argc == 2 && std::string(argv[1]) == "late_error" ? 11 : 0;
}
"""


def pending():
    # The request is already admitted. No client delivery proof exists yet.
    def sample(t, active):
        return dict(pid=42, generation="a"*32, interval=[1, 1000], revision=1,
                    refused=0, admitted=active, completed=0, active=active,
                    pending=0, unknown=0, at=t), t-1, t+1
    trace = ControlWitness(42, "a"*32, (1, 1000), *sample(10, 0), max_lease_ns=ARCHIVE.max_lease_ns)
    trace.observe(*sample(20, 0), event="headers")
    trace.observe(*sample(30, 1), event="body", proof=True)
    return trace, sample


class AbortExit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.stub = str(Path(temp.name) / "cpu")
        sp.run(["c++", "-std=c++17", "-I", str(HERE), "-x", "c++", "-",
                "-o", cls.stub, "-lrt"], input=STUB, text=True, check=True, timeout=20)

    def exercise(self, mode, expected):
        trace, sample = pending()
        barrier = ExitBarrier()
        self.addCleanup(barrier.close)
        fd = barrier.child.fileno()
        with InferencePipe().owned() as pipe:
            proc = sp.Popen([self.stub, mode], stdin=pipe.reader, pass_fds=(fd,),
                            env={"NEURO_BC_EXIT_FD": str(fd)})
            try:
                barrier.child.close()
                pipe.child_started()
                parent = SimpleNamespace(pid=os.getpid(),
                                         live=lambda pid: self.assertEqual(pid, os.getpid()))

                def live(pid):
                    self.assertEqual(proc.pid, pid)
                    self.assertIsNone(proc.poll())

                worker = SimpleNamespace(pid=proc.pid, live=live)
                trial = SimpleNamespace(parent=parent, worker=worker, observed=2,
                                        closed=False, absent=False)
                until = time.monotonic_ns() + 2_000_000_000
                for seq in (2, 3):
                    self.assertEqual(pipe.send(Decision(0, False, "hold")), seq)
                while not barrier.requested:
                    self.assertTrue(select.select([barrier.monitor], [], [], 1)[0])
                    barrier.before_sample()
                # Even a complete D/EOF cannot release a still-visible worker.
                barrier.after_sample(trial, self.fail, until, empty=False)
                self.assertFalse(barrier.released)
                if mode != "visible":
                    trial.absent = True

                    def check():
                        self.assertEqual(trace.observe(*sample(40, 1)), "body")
                        self.assertTrue(pipe.active)
                        self.assertEqual(pipe.sequence, 3)

                    barrier.after_sample(trial, check, until, empty=True)
                else:
                    # Keep zero duty while waiting for the worker's own deadline.
                    while proc.poll() is None and time.monotonic_ns() < until:
                        try:
                            proc.wait(timeout=0.04)
                        except sp.TimeoutExpired:
                            if proc.poll() is None:
                                try:
                                    pipe.send(Decision(0, False, "hold"))
                                except BrokenPipeError:
                                    break
                self.assertEqual(proc.wait(timeout=1), expected)
                if mode == "visible":
                    with self.assertRaises(RuntimeError):
                        barrier.require_release()
                else:
                    barrier.require_release()
                self.assertEqual(trace.phase, "body")
                self.assertEqual(trace.delta, (1, 0))
                self.assertEqual(barrier.released and proc.returncode == 0, mode == "clean")
            finally:
                if proc.poll() is None:
                    proc.kill()
                proc.wait(timeout=2)

    def test_release_during_delivery(self):
        self.exercise("clean", 0)

    def test_no_release_while_visible(self):
        self.exercise("visible", 9)

    def test_child_error_after_exchange(self):
        self.exercise("late_error", 11)


if __name__ == "__main__":
    unittest.main()
