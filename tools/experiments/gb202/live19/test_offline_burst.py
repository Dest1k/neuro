# SPDX-License-Identifier: MIT
"""CPU-only finite-runner tests with anonymous pipes and a real BCEXIT7 socket."""
from contextlib import ExitStack
import os
from pathlib import Path
import socket
import sys
import time
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here), str(here.parent), str(here.parent / "bcexit7")]
import offline_burst as burst


def stream(raw):
    reader, writer = os.pipe()
    with os.fdopen(writer, "wb") as file:
        file.write(raw)
    return os.fdopen(reader, "rb")


class Process:
    pid = 12345

    def __init__(self, rc, out, err):
        self.returncode = rc
        self.stdout = stream(out)
        self.stderr = stream(err)

    def poll(self):
        return self.returncode

    def wait(self, timeout):
        return self.returncode


class Monitor:
    def __init__(self):
        self.used = False
        self.release = True
        self.clean = True
        self.requested = False

    def launch_worker(self, spawn, deadline, check):
        if self.used:
            raise AssertionError("duplicate launch")
        self.used = True
        trial, barrier = spawn()
        self.trial = trial
        trial.absent, trial.observed = True, 4
        # The sender must stay connected through E and have half-closed
        # its writing side following D. No GPU or host child is created.
        with self.child:
            self.child.sendall(b"D")
            self.child.shutdown(socket.SHUT_WR)
            barrier.before_sample()
            self.requested = barrier.requested
            barrier.after_sample(trial, check, deadline, self.release)
            if self.release and self.child.recv(2) != b"E":
                raise AssertionError("exit barrier")
        return True

    def worker_state(self):
        return dict(absent=True, released=self.release, pid=self.trial.worker.pid, observed=4)

    def worker_gone(self):
        return self.clean

    def worker_contexts(self):
        return (b"[10,11,[null,null,null,null]]\n",)


class TestEvidence(unittest.TestCase):
    def test_inventory_does_not_infer_mode(self):
        kit = Path("/kit")
        for prefix, other in ((None, burst.CUT_FILES), (1, burst.FILES), (15, burst.FILES)):
            with patch.object(burst, "directory"), patch.object(os, "listdir", return_value=list(other)):
                with self.assertRaisesRegex(RuntimeError, "kit inventory"):
                    burst.verify_kit(kit, 1000, prefix=prefix)
        with patch.object(burst, "directory"), patch.object(os, "listdir", return_value=list(burst.CUT_FILES)):
            with patch.object(burst, "data", return_value=b"changed"):
                with self.assertRaisesRegex(RuntimeError, "kit contents"):
                    burst.verify_kit(kit, 1000, prefix=1)
        for prefix in (True, 1.0, "15", 2, 0, 16):
            with self.assertRaisesRegex(RuntimeError, "cut prefix"):
                burst.verify_kit(kit, 1000, prefix=prefix)

    def test_partial_lost_race(self):
        uid = os.getuid()
        with tempfile.TemporaryDirectory() as name:
            path = Path(name).resolve()
            self.assertEqual(path.stat().st_gid, uid)
            pair = path / "pair"
            pair.mkdir(mode=0o700)
            raw = b"NMLEDG01" + (1).to_bytes(4, "little") + b"1" + bytes(32)
            for tag in burst.JOURNALS:
                f = pair / tag
                f.write_bytes(raw)
                f.chmod(0o600)
                if tag != "second":
                    (pair / (tag + ".lock")).touch(mode=0o600)
            result = dict(rc=3)
            burst.capture(path, uid, result)
            self.assertEqual(result["locks"], ["template.lock", "first.lock"])
            with self.assertRaises(RuntimeError):
                burst.capture(path, uid, dict(rc=0))
            (pair / "second").write_bytes(raw[:-1] + b"X")
            with self.assertRaises(RuntimeError):
                burst.capture(path, uid, dict(rc=3))
            (pair / "second.lock").touch(mode=0o600)
            result = dict(rc=3)
            burst.capture(path, uid, result)
            self.assertEqual(result["locks"], [tag + ".lock" for tag in burst.JOURNALS])
            self.assertNotEqual(result["journals"]["template"], result["journals"]["second"])
            burst.capture(path, uid, dict(rc=0))
            (pair / "second.lock").write_bytes(b"x")
            with self.assertRaises(RuntimeError):
                burst.capture(path, uid, dict(rc=0))


class TestRuntime(unittest.TestCase):
    def setUp(self):
        self.widths = (1, 2)
        self.prefix = None
        self.verified = []
        self.device = "GPU-12345678-4321-1234-4321-abcdef123456"
        self.monitor = Monitor()
        self.rc, self.raw, self.err = 0, b"{}\n", b""
        self.current = self.protect = lambda: True
        self.calls = 0
        self.finish = []
        self.end = time.monotonic_ns() + 2_000_000_000
        # Keep test filesystem and process identity checks out of the parent.
        stack = ExitStack()
        self.addCleanup(stack.close)
        for obj, attr, mock in [
            (burst, "verify_kit", self.verify),
            (burst, "Trial", self.trial),
            (burst, "capture", self.capture),
            (burst, "directory", lambda *a: None),
            (burst, "empty", lambda pid: True),
            (burst, "subprocess", SimpleNamespace(PIPE=-1, DEVNULL=-3, Popen=self.popen)),
            (burst, "sys", SimpleNamespace(executable=sys.executable,
                                          flags=SimpleNamespace(isolated=True, no_site=True,
                                                                dont_write_bytecode=True))),
            (os, "getuid", lambda: 0), (os, "geteuid", lambda: 0),
            (os, "getpgid", lambda pid: pid), (os, "listdir", lambda path: []),
        ]:
            stack.enter_context(patch.object(obj, attr, mock))

    def verify(self, kit, uid, *, prefix=None):
        self.assertEqual((kit, uid, prefix), (Path("/kit"), 1000, self.prefix))
        self.verified.append(prefix)
        return self.reduce

    def trial(self, pid, uid, image, interpreter, group):
        binary = "burst137" if self.prefix is None else "cut138"
        self.assertEqual((pid, uid, image), (Process.pid, 1000, Path("/kit") / binary))
        self.assertEqual(interpreter, sys.executable)

        def identity(n):
            return SimpleNamespace(pid=n, birth=n+2, exited=lambda: True, close=lambda: None,
                                   live=lambda actual: self.assertEqual(n, actual))

        def finish(*args):
            self.finish.append(args)
            trial.closed = True

        trial = SimpleNamespace(parent=identity(pid), worker=identity(pid+1), finish=finish, closed=False)
        return trial

    def popen(self, args, **opts):
        self.calls += 1
        self.assertEqual(opts["env"]["CUDA_VISIBLE_DEVICES"], self.device)
        self.assertNotIn("BUFFER17_FAULT", opts["env"])
        self.assertEqual((opts["user"], opts["group"], opts["extra_groups"]), (1000, 1000, []))
        self.assertTrue(opts["start_new_session"])
        self.assertEqual(args[1:3], ["-IBS", "/kit/parent.py"])
        if self.prefix is None:
            self.assertEqual(args[3:6], ["--isolated-pair", "/kit/burst137", burst.FILES["burst137"][1]])
            self.assertEqual(args[6:], ["/scratch/pair", *map(str, self.widths)])
        else:
            self.assertEqual(args[3:6], ["--isolated-cut", "/kit/cut138", burst.CUT_FILES["cut138"][1]])
            self.assertEqual(args[6:], ["/scratch/pair", "16", str(self.prefix)])
        fd, = opts["pass_fds"]
        self.assertEqual(str(fd), opts["env"]["NEURO_BC_EXIT_FD"])
        self.monitor.child = socket.socket(fileno=os.dup(fd))
        return Process(self.rc, self.raw, self.err)

    def capture(self, path, uid, report):
        self.assertEqual(path, Path("/scratch"))
        report["journals"] = {"first": "aa", "second": "bb", "template": "cc"}

    def reduce(self, raw, *, pid, contexts, start_ns, end_ns, **options):
        self.assertEqual(raw, self.raw)
        self.assertEqual(pid, Process.pid+1)
        self.assertLess(start_ns, end_ns)
        self.assertEqual(contexts, self.monitor.worker_contexts())
        if self.prefix is not None:
            self.assertEqual(options, dict(width=16, prefix=self.prefix))
            return dict(backend="sm120", first=dict(width=2, prefix=1, cancelled=1, held=dict(count=2)),
                        second=dict(width=16, prefix=self.prefix, cancelled=16-self.prefix, held=dict(count=2)))
        self.assertEqual(options, dict(widths=self.widths))
        return dict(backend="sm120", first=dict(width=self.widths[0], held=dict(count=2)),
                    second=dict(width=self.widths[1], held=dict(count=2)))

    def invoke(self):
        return burst.run("/kit", "/scratch", self.widths, self.device, 1000, self.monitor,
                         self.protect, self.end, current=self.current, prefix=self.prefix)

    def success(self):
        result = self.invoke()
        self.assertTrue(self.monitor.requested and result["group_empty"] and result["released"])
        self.assertEqual(self.finish, [(0, True, True, True)])
        self.assertEqual(result["widths"], list(self.widths))
        self.assertEqual(self.verified, [self.prefix, self.prefix])
        if self.prefix is None:
            self.assertNotIn("prefix", result)
        else:
            self.assertEqual(result["prefix"], self.prefix)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["raw"], self.raw.decode())
        self.assertEqual(self.calls, 1)

    def test_cut_one(self):
        self.widths, self.prefix = (2, 16), 1
        self.success()

    def test_cut_fifteen(self):
        self.widths, self.prefix = (2, 16), 15
        self.success()

    def test_cut_selection_refused(self):
        self.widths = (2, 16)
        for self.prefix in (None, True, 1.0, "15", 0, 8, 16):
            self.failure(False)
        self.prefix = 1
        for self.widths in ((16, 2), (1, 16), (2, 1), (2, 16.0), (2, 8)):
            self.failure(False)
        self.assertEqual(self.verified, [])

    def test_cut_inconclusive(self):
        self.widths, self.prefix = (2, 16), 15
        self.rc, self.raw = 3, b""
        result = self.invoke()
        self.assertEqual(self.verified, [15, 15])
        self.assertTrue(result["released"] and self.monitor.trial.closed)
        self.assertEqual((result["status"], result["report"]), ("inconclusive", None))
        self.assertEqual((result["widths"], result["prefix"]), ([2, 16], 15))
        self.assertEqual(set(result["journals"]), set(burst.JOURNALS))
        self.assertFalse(self.finish)

    def test_cut_bad_prefix(self):
        self.widths, self.prefix = (2, 16), 15
        reduce = self.reduce
        def changed(*args, **kw):
            report = reduce(*args, **kw)
            report["second"].update(prefix=1, cancelled=15)
            return report
        self.reduce = changed
        self.failure()

    def test_cut_missing_first_hold(self):
        self.widths, self.prefix = (2, 16), 1
        reduce = self.reduce
        def changed(*args, **kw):
            report = reduce(*args, **kw)
            report["first"]["held"]["count"] = 1
            return report
        self.reduce = changed
        self.failure()

    def test_reference_first(self):
        self.success()

    def test_reference_second(self):
        self.widths = (2, 1)
        self.success()

    def test_width_four_first(self):
        self.widths = (4, 1)
        self.success()

    def test_width_four_second(self):
        self.widths = (1, 4)
        self.success()

    def test_width_eight_first(self):
        self.widths = (8, 1)
        self.success()

    def test_width_eight_second(self):
        self.widths = (1, 8)
        self.success()

    def test_width_sixteen_first(self):
        self.widths = (16, 1)
        self.success()

    def test_width_sixteen_second(self):
        self.widths = (1, 16)
        self.success()

    def test_inconclusive_retains_checkpoints(self):
        self.rc, self.raw = 3, b""
        result = self.invoke()
        self.assertTrue(result["released"] and self.monitor.trial.closed)
        self.assertFalse(self.finish)
        self.assertEqual(result["status"], "inconclusive")
        self.assertIsNone(result["report"])
        self.assertEqual(set(result["journals"]), set(burst.JOURNALS))

    def failure(self, launched=True):
        with self.assertRaises(RuntimeError) as err:
            self.invoke()
        self.assertEqual(err.exception.evidence["launched"], launched)
        self.assertEqual(self.calls, int(launched))
        self.assertEqual(err.exception.evidence["status"], "failed")
        self.assertFalse(self.finish)
        return err.exception.evidence

    def test_order_refused(self):
        for self.widths in ((True, 2), (True, 8), (8, 1.0), (1, 32), (32, 1), (2, 4), (16, 8),
                            (2, 8), (8, 4), (8, 8), (1, 1), (), (2, 1, 2)):
            self.failure(False)

    def test_unprotected_refused(self):
        self.protect = lambda: False
        self.failure(False)

    def test_revoked_at_launch(self):
        self.current = lambda: False
        self.failure(False)

    def test_expired(self):
        self.end = time.monotonic_ns() - 1
        self.failure(False)

    def test_device_list_refused(self):
        self.device += "," + self.device
        self.failure(False)

    def test_exit_without_e(self):
        self.monitor.release = False
        self.failure()

    def test_exit_still_occupied(self):
        self.monitor.clean = False
        self.failure()

    def test_missing_trace(self):
        self.raw = b""
        self.failure()

    def test_inconclusive_with_trace(self):
        self.rc = 3
        self.failure()

    def test_stderr(self):
        self.err = b"private diagnostic"
        self.assertNotIn(self.err.decode(), str(self.failure()))

    def test_read_cap(self):
        # A regular pipe may hold less than 8193 bytes. Use two ready reads.
        with patch.object(os, "read", side_effect=[b"x" * 8192, b"x"]):
            self.failure()


if __name__ == "__main__":
    unittest.main()
