"""Own single-use CPU children only. Linux pidfd tests without server access."""

import os
import select
import signal
import subprocess
import sys
import threading
import time
import unittest
from contextlib import ExitStack, contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from experiments.gb202 import exit_status
from experiments.gb202.exit_status import record_reap, wait_bound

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

    def test_notice_must_be_open_and_unclaimed_before_wait(self):
        with child() as (p, ident, gate, start):
            release(p, gate)
            self.assertTrue(ready(ident.pfd, 3000))
            # Refuse mixed or partial interfaces, even with finished=False.
            gate.ack_phase = "open"
            with patch.object(os, "waitid") as wait:
                with self.assertRaisesRegex(RuntimeError, "unbound"):
                    wait_bound(p, ident, gate, start)
                del gate.finished
                with self.assertRaisesRegex(RuntimeError, "unbound"):
                    wait_bound(p, ident, gate, start)
                gate.ack_once = threading.Lock()
                for phase in ("writing", "written", "failed", None, "unknown"):
                    gate.ack_phase = phase
                    with (
                        self.subTest(phase=phase),
                        self.assertRaisesRegex(RuntimeError, "unbound"),
                    ):
                        wait_bound(p, ident, gate, start)
                gate.ack_phase = "open"
                with gate.ack_once, self.assertRaisesRegex(RuntimeError, "unbound"):
                    wait_bound(p, ident, gate, start)
                wait.assert_not_called()
            self.assertIsNone(p.returncode)
            self.assertEqual(wait_bound(p, ident, gate, start), 0)

    def test_notice_claimed_during_status_consumption(self):
        with child("fail") as (p, ident, gate, start):
            del gate.finished
            gate.ack_phase = "open"
            gate.ack_once = threading.Lock()
            release(p, gate)
            real_waitid = os.waitid

            def consume(*args):
                row = real_waitid(*args)
                self.assertTrue(gate.ack_once.acquire(False))
                return row

            with patch.object(os, "waitid", side_effect=consume) as wait:
                with self.assertRaisesRegex(RuntimeError, "unbound"):
                    wait_bound(p, ident, gate, start)
                self.assertEqual(p.returncode, 37)
                wait.assert_called_once()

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

    def test_strict_status_boundary_and_late_zero(self):
        # The child has physically exited. Only the controller clock is moved.
        for stage in ("entry", "ready", "before_status", "in_status"):
            for delta in (-1, 0, 1):
                with self.subTest(stage=stage, delta=delta):
                    self.check_status_boundary(stage, delta)

    def check_status_boundary(self, stage, delta):
        with child() as (p, ident, gate, start):
            release(p, gate)
            self.assertTrue(ready(gate.fd, 3000))
            clock = SimpleNamespace(now=start)
            clock.monotonic_ns = lambda: clock.now

            def advance(point):
                if point == stage:
                    clock.now = start + 7_300_000_000 + delta

            def observed():
                advance("before_status")
                return ready(ident.pfd)

            def polled(_):
                advance("ready")
                return [(ident.pfd, select.POLLIN)]

            real_waitid = os.waitid

            def consumed(*args):
                row = real_waitid(*args)
                advance("in_status")
                return row

            ident.exited = observed
            advance("entry")
            poller = SimpleNamespace(register=lambda *_: None, poll=polled)
            selector = SimpleNamespace(poll=lambda: poller, POLLIN=select.POLLIN)
            with (
                patch.object(exit_status, "time", clock),
                patch.object(exit_status, "select", selector),
                patch.object(os, "waitid", side_effect=consumed) as wait,
                patch.object(signal, "pidfd_send_signal") as send,
            ):
                if delta < 0:
                    self.assertEqual(wait_bound(p, ident, gate, start), 0)
                else:
                    with self.assertRaises(subprocess.TimeoutExpired):
                        wait_bound(p, ident, gate, start, stop_on_timeout=True)
                wait.assert_called_once_with(
                    os.P_PIDFD, ident.pfd, os.WEXITED | os.WNOHANG
                )
                send.assert_not_called()
                self.assertEqual(p.returncode, 0)

    def test_cleanup_error_preserves_timeout(self):
        with child() as (p, ident, gate, start):
            gate.released = True
            with (
                patch.object(
                    signal, "pidfd_send_signal", side_effect=PermissionError
                ) as send,
                patch.object(os, "waitid") as wait,
                self.assertRaises(subprocess.TimeoutExpired) as caught,
            ):
                wait_bound(
                    p, ident, gate, start, command_end_ns=start, stop_on_timeout=True
                )
            send.assert_called_once_with(ident.pfd, signal.SIGKILL)
            wait.assert_not_called()
            self.assertIsNone(p.returncode)
            self.assertIn(
                "cleanup unconfirmed: PermissionError", caught.exception.__notes__
            )

    def test_expired_budget_for_own_blocked_child(self):
        with child() as (p, ident, gate, start):
            gate.released = True
            with (
                patch.object(os, "waitid", wraps=os.waitid) as wait,
                self.assertRaises(subprocess.TimeoutExpired),
            ):
                wait_bound(p, ident, gate, start - 7_301_000_000, stop_on_timeout=True)
            wait.assert_called_once_with(os.P_PIDFD, ident.pfd, os.WEXITED | os.WNOHANG)
            self.assertEqual(p.returncode, -signal.SIGKILL)


class ObserverDelivery(unittest.TestCase):
    def test_receipt_requires_an_explicit_read(self):
        for ack in (None, False, 0, 1, "true"):
            with (
                self.subTest(ack=ack),
                self.assertRaisesRegex(ValueError, "unconfirmed"),
            ):
                exit_status.require_observer_delivery(ack, [31, 0, 0], (31, 700, 0, 0))

    def test_bind_saved_observer_to_launch(self):
        expected = (31, 700, 17, 18)
        exit_status.require_observer_delivery(True, [31, 17, 18], expected)
        for saved in ([32, 17, 18], [31, 18, 18], [31, 17, 19], [31, 18, 17]):
            with (
                self.subTest(saved=saved),
                self.assertRaisesRegex(ValueError, "inconsistent"),
            ):
                exit_status.require_observer_delivery(True, saved, expected)

    def test_reject_incomplete_or_ambiguous_identity(self):
        ok = [31, 0, 1]
        peer = (31, 700, 0, 1)
        for saved, expected in (
            (None, peer),
            (ok[:-1], peer),
            ([31, False, 1], peer),
            (ok, (31, 700, 0, True)),
            (ok, (31, 700, 0, 1.0)),
            (ok, (31, 0, 0, 1)),
            (ok, ok),
            ([0, 0, 1], (0, 700, 0, 1)),
            ([31, -1, 1], (31, 700, -1, 1)),
            ([31, 0, 2**32 - 1], (31, 700, 0, 2**32 - 1)),
        ):
            with (
                self.subTest(saved=saved, expected=expected),
                self.assertRaises(ValueError),
            ):
                exit_status.require_observer_delivery(True, saved, expected)


class FinalizeReceipt(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.pin = SimpleNamespace(deadline_ns=100)
        self.token = object()
        self.seal = object()
        self.receipt = ({"credit": False}, True)
        self.store = SimpleNamespace(commit=self.commit, read_receipt=self.read)

    def commit(self, root, witness, pin, token, status):
        self.assertEqual((root, witness, pin), ("op", "rx", self.pin))
        self.assertIs(token, self.token)
        self.calls.append(("commit", status))
        return self.seal

    def read(self, root, witness, pin, seal):
        self.assertEqual((root, witness, pin), ("op", "rx", self.pin))
        self.assertIs(seal, self.seal)
        self.calls.append("read")
        return self.receipt

    def finish(self, status=0, now=99):
        with patch.object(exit_status.time, "monotonic_ns", return_value=now):
            return exit_status.finalize_receipt(
                self.store, "op", "rx", self.pin, self.token, status
            )

    def test_delivery_and_diagnostic_eof_are_distinct(self):
        for bit in (True, False):
            with self.subTest(read=bit):
                self.calls.clear()
                self.receipt = ({"credit": False}, bit)
                seal, row, read = self.finish()
                self.assertIs(seal, self.seal)
                self.assertIs(row, self.receipt[0])
                self.assertIs(read, bit)
                self.assertEqual(self.calls, [("commit", 0), "read"])

    def test_written_file_does_not_publish_a_seal_on_read_failure(self):
        for point in ("commit", "read_receipt"):
            with self.subTest(point=point):
                self.calls.clear()
                error = InterruptedError(point)
                seal = row = read = None
                with (
                    patch.object(self.store, point, side_effect=error) as failed,
                    self.assertRaises(InterruptedError) as caught,
                ):
                    seal, row, read = self.finish()
                failed.assert_called_once()
                self.assertIs(caught.exception, error)
                self.assertEqual((seal, row, read), (None, None, None))
                expected = [] if point == "commit" else [("commit", 0)]
                self.assertEqual(self.calls, expected)

    def test_no_retry_or_read_on_failed_observer(self):
        for status in (75, -9, False):
            with self.subTest(status=status):
                self.calls.clear()
                with self.assertRaisesRegex(ValueError, "observer failed"):
                    self.finish(status)
                self.assertEqual(self.calls, [("commit", status)])

    def test_no_implicit_credit_or_unknown_read(self):
        for credit, read in ((True, True), (0, True), (False, None), (False, 1)):
            with self.subTest(credit=credit, read=read):
                self.receipt = ({"credit": credit}, read)
                with self.assertRaisesRegex(ValueError, "invalid observer receipt"):
                    self.finish()

    def test_readback_must_finish_before_deadline(self):
        with self.assertRaisesRegex(TimeoutError, "late observer readback"):
            self.finish(now=self.pin.deadline_ns)
        self.assertEqual(self.calls, [("commit", 0), "read"])


class ChildSnapshot(unittest.TestCase):
    def setUp(self):
        self.error = RuntimeError("initial operation failed")
        self.stamp = 99
        self.calls = 0

    def reader(self, *steps):
        def read():
            step = steps[self.calls]
            self.calls += 1
            if isinstance(step, BaseException):
                raise step
            self.stamp, text = step
            return text

        return exit_status.child_snapshot_reader(
            read, 100, self.error, lambda: self.stamp
        )

    def test_one_retry_for_all_passes(self):
        last = OSError("second read failure")
        snapshot = self.reader(InterruptedError(), (98, "31 32"), (99, "33"), last)
        self.assertEqual(snapshot(), [31, 32])
        self.assertEqual(snapshot(), [33])
        with self.assertRaises(OSError) as exc:
            snapshot()
        self.assertIs(exc.exception, last)
        self.assertEqual(self.calls, 4)
        self.assertIn("children not confirmed clear", self.error.__notes__)

    def test_parse_whole_snapshot_before_returning_any_child(self):
        snapshot = self.reader((98, "31 malformed"), (99, "32"), (99, ""))
        self.assertEqual(snapshot(), [32])
        self.assertEqual(snapshot(), [])
        self.assertEqual(self.error.__notes__, ["children read: ValueError"])

    def test_final_check_shares_retry_and_deadline(self):
        for stamp in (99, 100, 101):
            with self.subTest(stamp=stamp):
                self.calls = 0
                snapshot = self.reader((98, "31"), KeyboardInterrupt(), (stamp, ""))
                self.assertEqual(snapshot(), [31])
                if stamp < 100:
                    self.assertEqual(snapshot(), [])
                else:
                    with self.assertRaisesRegex(TimeoutError, "late empty"):
                        snapshot()
                    self.assertIn("children not confirmed clear", self.error.__notes__)
                self.assertEqual(self.calls, 3)

    def test_expired_read_or_unexpected_error_is_not_retried(self):
        for stamp, error in ((100, InterruptedError()), (99, RuntimeError())):
            with self.subTest(stamp=stamp):
                self.calls = 0
                self.stamp = stamp
                with self.assertRaises(type(error)) as exc:
                    self.reader(error)()
                self.assertIs(exc.exception, error)
                self.assertEqual(self.calls, 1)

    def test_persistent_failure_preserves_initial_exception(self):
        snapshot = self.reader(OSError("read"), OSError("repeat"))

        def cleanup():
            try:
                raise self.error
            except RuntimeError as err:
                try:
                    snapshot()
                except OSError as extra:
                    err.add_note("drain: " + type(extra).__name__)
                raise

        with self.assertRaises(RuntimeError) as caught:
            cleanup()
        self.assertIs(caught.exception, self.error)
        self.assertEqual(self.calls, 2)
        self.assertEqual(
            self.error.__notes__,
            [
                "children read: OSError",
                "children read: OSError",
                "children not confirmed clear",
                "drain: OSError",
            ],
        )

    def test_expiry_does_not_hide_remaining_children(self):
        snapshot = self.reader((101, "31"), (102, ""))
        self.assertEqual(snapshot(), [31])
        with self.assertRaises(TimeoutError):
            snapshot()


class CompletionDeadline(unittest.TestCase):
    def test_strict_record_and_notification_boundary(self):
        for stage in ("hash", "write", "notify"):
            for delta in (-1, 0, 1):
                with self.subTest(stage=stage, delta=delta):
                    self.check_completion_boundary(stage, delta)

    def check_completion_boundary(self, stage, delta):
        start = 100
        clock = SimpleNamespace(now=start)
        clock.monotonic_ns = lambda: clock.now
        effects = []

        def advance(point):
            effects.append(point)
            if point == stage:
                clock.now = start + 7_500_000_000 + delta

        def finish():
            advance("hash")
            record_reap(
                0,
                lambda: advance("write"),
                lambda rc: advance("notify"),
                start_ns=start,
                command_end_ns=start + 9_000_000_000,
            )

        with patch.object(exit_status, "time", clock):
            if delta < 0:
                finish()
            else:
                with self.assertRaisesRegex(RuntimeError, "late"):
                    finish()
        expected = ["hash", "write", "notify"]
        self.assertEqual(
            effects,
            expected if delta < 0 else expected[: expected.index(stage) + 1],
        )

    def test_invalid_or_expired_record_has_no_effect(self):
        def forbidden(*args):
            self.fail("unexpected write or notification")

        for rc in (False, None, -65, 256):
            with self.subTest(rc=rc), self.assertRaises(ValueError):
                record_reap(rc, forbidden, forbidden, start_ns=time.monotonic_ns())
        start = time.monotonic_ns()
        with self.assertRaisesRegex(RuntimeError, "late before end"):
            record_reap(0, forbidden, forbidden, start_ns=start, command_end_ns=start)

    @unittest.skipUnless(sys.platform == "linux", "Linux pipe accounting")
    def test_sent_byte_and_zero_exit_do_not_prove_receipt(self):
        for mode, remaining in (("read", b"0"), ("skip", b"1")):
            with self.subTest(mode=mode):
                self.check_pipe_reader(mode, remaining)

    def check_pipe_reader(self, mode, remaining):
        reader = """
import fcntl, os, signal, struct, sys, termios
signal.alarm(5)
fd = int(sys.argv[1])
if os.read(0, 1) != b"G":
    os._exit(99)
if sys.argv[2] == "read" and os.read(fd, 1) != b"R":
    os._exit(98)
queued = fcntl.ioctl(fd, termios.FIONREAD, bytes(4))
print(struct.unpack("I", queued)[0])
"""
        with ExitStack() as stack:
            rd, wr = os.pipe2(os.O_NONBLOCK | os.O_CLOEXEC)
            stack.callback(os.close, rd)
            stack.callback(os.close, wr)
            observer = stack.enter_context(
                subprocess.Popen(
                    [sys.executable, "-IBS", "-c", reader, str(rd), mode],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    pass_fds=(rd,),
                    env={},
                )
            )
            events = []
            record_reap(
                0,
                lambda: events.append("record"),
                lambda rc: events.append(os.write(wr, b"R")),
                start_ns=time.monotonic_ns(),
            )
            self.assertEqual(events, ["record", 1])
            raw, _ = observer.communicate(b"G", timeout=3)
            self.assertEqual(observer.returncode, 0)
            self.assertEqual(raw.strip(), remaining)

    def test_record_survives_failed_notification_without_retry(self):
        effects = []

        def notify(rc):
            effects.append(rc)
            raise BrokenPipeError

        with self.assertRaises(BrokenPipeError):
            record_reap(
                37,
                lambda: effects.append("record"),
                notify,
                start_ns=time.monotonic_ns(),
            )
        self.assertEqual(effects, ["record", 37])


if __name__ == "__main__":
    unittest.main()
