"""Linux CPU-only tests. A local child delegates to the C++ test executable."""
import os
from pathlib import Path
import select
import socket
import subprocess as sp
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
from bct_identity import Trial
from observer import ExitBarrier

PARENT = """
import os, subprocess as sp, sys
fd = int(os.environ['NEURO_BC_EXIT_FD'])
with sp.Popen(sys.argv[1:], pass_fds=(fd,), stdin=sp.PIPE, stdout=sp.PIPE) as w:
    os.close(fd)
    if w.stdout.readline() != b'pinned\\n':
        raise RuntimeError('missing child')
    print(w.pid, flush=True)
    w.communicate(input=sys.stdin.buffer.read(1), timeout=3)
    sys.exit(w.returncode)
"""


def ready(fd):
    if not select.select([fd], [], [], 3)[0]:
        raise TimeoutError("no response")


class TestExit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.probe = Path(cls.temp.name) / "probe"
        sp.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                str(HERE / "probe.cpp"), "-o", str(cls.probe)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        self.b = ExitBarrier()
        self.addCleanup(self.b.close)

    def launch(self, mode="ok"):
        fd = self.b.child.fileno()
        self.p = sp.Popen([sys.executable, "-IBS", "-c", PARENT, self.probe, mode],
                          pass_fds=(fd,), env=dict(os.environ, NEURO_BC_EXIT_FD=str(fd)),
                          stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.PIPE)
        self.b.child.close()
        self.addCleanup(self.p.__exit__, None, None, None)
        ready(self.p.stdout)
        pid = int(self.p.stdout.readline())
        job = Trial(self.p.pid, os.getuid(), self.probe, sys.executable,
                    Path("/proc/self/cgroup").read_bytes())
        def cleanup():
            if not job.closed:
                job.parent.close()
                if job.worker:
                    job.worker.close()
        self.addCleanup(cleanup)
        job.observe(0, pid)
        job.observe(0, pid)
        self.until = time.monotonic_ns() + 2_000_000_000
        self.b.before_sample()
        self.assertFalse(self.b.pending)
        self.p.stdin.write(b"G")
        self.p.stdin.flush()
        ready(self.b.monitor)
        return job

    def request(self):
        self.b.before_sample()
        if not self.b.requested:
            ready(self.b.monitor)
            self.b.before_sample()
        self.assertTrue(self.b.requested)

    def test_release(self):
        trial = self.launch()
        # A previous observation cannot authorize a request arriving mid-sample.
        self.b.after_sample(trial, lambda: None, self.until, True)
        self.assertFalse(self.b.released)
        self.request()
        trial.observe(0, trial.worker.pid)
        self.b.after_sample(trial, lambda: None, self.until, False)
        self.assertFalse(self.b.released)
        trial.observe(0, None)
        self.b.after_sample(trial, lambda: None, self.until, True)
        self.b.require_release()
        self.b.before_sample()
        self.b.after_sample(trial, self.fail, self.until, True)
        self.assertEqual(self.p.communicate(timeout=3), (b"", b""))
        self.assertEqual(self.p.returncode, 0)
        trial.finish(self.p.returncode, True, True, True)
        self.assertTrue(trial.closed)

    def test_refusals(self):
        trial = self.launch()
        self.request()
        trial.observe(0, None)
        with self.assertRaises(RuntimeError):
            self.b.after_sample(trial, lambda: None, 0, True)
        def revoked():
            raise RuntimeError("demand")
        with self.assertRaisesRegex(RuntimeError, "demand"):
            self.b.after_sample(trial, revoked, self.until, True)
        with patch.object(trial.worker, "live", side_effect=FileNotFoundError()):
            with self.assertRaises(FileNotFoundError):
                self.b.after_sample(trial, lambda: None, self.until, True)
        with self.assertRaises(RuntimeError):
            self.b.require_release()
        self.b.close()
        self.assertIn(b"missing observer release", self.p.communicate(timeout=3)[1])
        self.assertNotEqual(self.p.returncode, 0)

    def test_bad_reset(self):
        self.launch("fail")
        with self.assertRaisesRegex(RuntimeError, "missing or malformed"):
            self.b.before_sample()
        self.assertIn(b"reset failed", self.p.communicate(timeout=3)[1])
        self.assertNotEqual(self.p.returncode, 0)

    def test_lost_reply(self):
        self.launch()
        self.request()
        self.assertIn(b"missing observer release", self.p.communicate(timeout=3)[1])
        self.assertNotEqual(self.p.returncode, 0)

    def test_truncated_reply(self):
        self.launch()
        self.request()
        self.b.monitor.send(b"EE")
        self.assertIn(b"missing observer release", self.p.communicate(timeout=3)[1])
        self.assertNotEqual(self.p.returncode, 0)

    def test_duplicate(self):
        self.b.child.send(b"D")
        self.b.before_sample()
        self.assertFalse(self.b.requested)
        self.b.child.send(b"D")
        self.b.child.shutdown(socket.SHUT_WR)
        with self.assertRaisesRegex(RuntimeError, "duplicate"):
            self.b.before_sample()

    def test_bad_descriptor(self):
        for fd in ("", "2", "03", "4x", "999999999999"):
            run = sp.run([self.probe, "ok"], env=dict(NEURO_BC_EXIT_FD=fd),
                         capture_output=True, timeout=3)
            self.assertEqual(run.returncode, 1)
            self.assertEqual(run.stdout, b"")


if __name__ == "__main__":
    unittest.main()
