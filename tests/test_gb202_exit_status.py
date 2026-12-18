"""Own single-use CPU children only. Linux pidfd tests without server access."""

import os
import select
import signal
import subprocess
import sys
import time
import unittest
from contextlib import ExitStack, contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from experiments.gb202.exit_status import wait_bound

CHILD = """
import os, signal, sys
signal.alarm(5)
mode = sys.argv[1]
if mode == "early_eof":
    os.close(1)
if os.read(0, 1) != b"G":
    os._exit(99)
if mode == "signal":
    signal.raise_signal(signal.SIGTERM)
os._exit(37 if mode == "fail" else 0)
"""


def ready(fd, timeout_ms=0):
    poller = select.poll()
    poller.register(fd, select.POLLIN)
    return any(mask & select.POLLIN for _, mask in poller.poll(timeout_ms))


@contextmanager
def child(mode="ok"):
    with ExitStack() as stack:
        start = time.monotonic_ns()
        p = stack.enter_context(
            subprocess.Popen(
                [sys.executable, "-IBS", "-c", CHILD, mode],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                env={},
            )
        )
        fd = os.pidfd_open(p.pid)
        stack.callback(os.close, fd)
        retained = os.dup(fd)
        stack.callback(os.close, retained)
        stat = os.fstat(retained)
        pin = SimpleNamespace(pidfd=(stat.st_dev, stat.st_ino))
        identity = SimpleNamespace(pid=p.pid, pfd=fd, exited=lambda: ready(fd))
        gate = SimpleNamespace(
            bound=True, released=False, finished=False, proc=p, fd=retained, pin=pin
        )
        if ready(fd):
            raise AssertionError("exited before binding")
        yield p, identity, gate, start


def release(p, gate):
    gate.released = True
    p.stdin.write(b"G")
    p.stdin.close()


@unittest.skipUnless(
    sys.platform == "linux" and hasattr(os, "P_PIDFD") and hasattr(os, "pidfd_open"),
    "Linux pidfd required",
)
class ExitStatus(unittest.TestCase):
    def test_only_one_status_even_when_pidfd_stays_ready(self):
        for mode, rc in (("ok", 0), ("fail", 37), ("signal", -signal.SIGTERM)):
            with self.subTest(mode=mode), child(mode) as (p, identity, gate, start):
                release(p, gate)
                self.assertEqual(wait_bound(p, identity, gate, start), rc)
                self.assertEqual(p.returncode, rc)
                self.assertTrue(ready(gate.fd))
                with self.assertRaisesRegex(RuntimeError, "unbound"):
                    wait_bound(p, identity, gate, start)
                with self.assertRaises(ChildProcessError):
                    os.waitid(os.P_PIDFD, gate.fd, os.WEXITED | os.WNOHANG)

    def test_consumed_zero_and_nonzero_are_both_missing(self):
        for mode, expected in (("ok", 0), ("fail", 37)):
            with self.subTest(mode=mode), child(mode) as (p, identity, gate, start):
                release(p, gate)
                self.assertTrue(ready(gate.fd, 3000))
                row = os.waitid(os.P_PIDFD, gate.fd, os.WEXITED)
                self.assertEqual(
                    (row.si_code, row.si_status), (os.CLD_EXITED, expected)
                )
                try:
                    with self.assertRaises(ChildProcessError):
                        wait_bound(p, identity, gate, start)
                    self.assertIsNone(p.returncode)
                finally:
                    # Only the test consumed the status, so it owns cleanup.
                    p.returncode = row.si_status

    def test_popen_control(self):
        # Record the runtime's behavior without requiring that a future
        # Python release still substitutes zero when the status is lost.
        with child("fail") as (p, _, gate, _):
            release(p, gate)
            self.assertTrue(ready(gate.fd, 3000))
            row = os.waitid(os.P_PIDFD, gate.fd, os.WEXITED)
            self.assertEqual((row.si_code, row.si_status), (os.CLD_EXITED, 37))
            try:
                observed = p.wait(timeout=1)
            except ChildProcessError:
                observed = "ECHILD"
            finally:
                p.returncode = row.si_status
            print(f"control consumed=37 Popen.wait={observed}")

    def test_stdout_closed_while_alive(self):
        with child("early_eof") as (p, identity, gate, start):
            self.assertTrue(select.select([p.stdout], [], [], 3)[0])
            self.assertEqual(p.stdout.read(1), b"")
            self.assertFalse(ready(gate.fd))
            with self.assertRaisesRegex(RuntimeError, "unbound"):
                wait_bound(p, identity, gate, start)
            release(p, gate)
            self.assertEqual(wait_bound(p, identity, gate, start), 0)

    def test_two_distinct_children_cannot_be_joined(self):
        with child() as (p, ident, gate, start), child() as (_, other, _, _):
            release(p, gate)
            gate.fd = other.pfd
            with self.assertRaisesRegex(RuntimeError, "pidfd changed"):
                wait_bound(p, ident, gate, start)
            self.assertIsNone(p.returncode)

    def test_missing_status_does_not_publish_a_code(self):
        with child() as (p, ident, gate, start):
            release(p, gate)
            self.assertTrue(ready(gate.fd, 3000))
            for bad in (
                None,
                SimpleNamespace(si_pid=p.pid + 1, si_code=os.CLD_EXITED, si_status=0),
                SimpleNamespace(si_pid=p.pid, si_code=os.CLD_STOPPED, si_status=0),
                SimpleNamespace(si_pid=p.pid, si_code=os.CLD_EXITED, si_status=False),
                SimpleNamespace(si_pid=p.pid, si_code=os.CLD_KILLED, si_status=0),
            ):
                with (
                    self.subTest(row=bad),
                    patch.object(os, "waitid", return_value=bad),
                    self.assertRaises(RuntimeError),
                ):
                    wait_bound(p, ident, gate, start)
                self.assertIsNone(p.returncode)


if __name__ == "__main__":
    unittest.main()
