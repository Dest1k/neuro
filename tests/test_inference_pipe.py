"""Anonymous NIF1 pipe tests with a duplicated child-side fd, no subprocesses."""
from contextlib import contextmanager
import os
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import inference_control as control
from inference_control import Decision, InferencePipe, Policy, RequestGate


GRANT = Decision(1000, False, "idle")
HOLD = Decision(0, False, "request")


def idle():
    return SimpleNamespace(running=0, waiting=0, prefill=False, decoding=False,
                           ttft_ms=None, itl_ms=None, kv_fraction=.3)


class PipeTests(unittest.TestCase):
    def child(self, writer):
        fd = os.dup(writer.reader)
        self.addCleanup(os.close, fd)
        writer.child_started()
        return fd

    def frames(self, reader):
        data = bytearray()
        while chunk := os.read(reader, 4096):
            data.extend(chunk)
        frames = []
        for i, line in enumerate(data.splitlines(keepends=True), 1):
            self.assertRegex(line, rb"\ANIF1 [1-9]\d* [1-9]\d* \d+ [01]\n\Z")
            self.assertLess(len(line), 100)
            stamp, seq, duty, release = map(int, line.split()[1:])
            self.assertGreater(stamp, 0)
            self.assertEqual(seq, i)
            frames.append((duty, release))
        return frames

    def test_one_child_contiguous_frames_and_eof(self):
        pipe = InferencePipe()
        self.assertIsInstance(pipe, control.Writer)
        with self.assertRaises(RuntimeError):
            pipe.send(GRANT)
        with self.assertRaises(RuntimeError):
            _ = pipe.reader
        with pipe.owned() as writer:
            self.assertIs(pipe, writer)
            self.assertEqual(writer.sequence, 1)
            self.assertIs(type(writer.reader), int)
            self.assertFalse(os.get_inheritable(writer.reader))
            self.assertFalse(os.get_inheritable(writer._writer))
            self.assertFalse(os.get_blocking(writer._writer))
            with self.assertRaises(RuntimeError), pipe.owned():
                self.fail("second owner")
            self.assertEqual(writer.send(GRANT), 2)
            fd = self.child(writer)
            with self.assertRaises(RuntimeError):
                writer.child_started()
            with self.assertRaises(RuntimeError):
                _ = writer.reader
            self.assertEqual(writer.send(HOLD), 3)
            self.assertEqual(writer.send(Decision(17, False, "decode")), 4)
        self.assertFalse(pipe.active)
        self.assertEqual(self.frames(fd), [(0, 1), (1000, 0), (0, 0), (17, 0)])
        with self.assertRaises(RuntimeError), pipe.owned():
            self.fail("writer reopened")

    def test_normal_child_exit_never_requires_a_final_write(self):
        with patch.object(control.os, "write", wraps=os.write) as write, InferencePipe().owned() as writer:
            writer.child_started()  # No duplicate stays open.
        write.assert_called_once()
        self.assertFalse(writer.active)
        self.assertEqual(writer.sequence, 1)

    def test_spawn_exception_and_failure_during_setup_close_both_ends(self):
        pipe = InferencePipe()
        with patch.object(control.os, "close", wraps=os.close) as close:
            with self.assertRaisesRegex(RuntimeError, "spawn failed"), pipe.owned():
                raise RuntimeError("spawn failed")
            self.assertEqual(close.call_count, 2)
        for func in ("set_blocking", "write"):
            pipe = InferencePipe()
            with self.subTest(func=func), patch.object(control.os, func, side_effect=OSError), \
                    patch.object(control.os, "close", wraps=os.close) as close:
                with self.assertRaises(OSError), pipe.owned():
                    self.fail("pipe setup unexpectedly succeeded")
                self.assertEqual(close.call_count, 2)
                self.assertFalse(pipe.active)
                with self.assertRaises(RuntimeError), pipe.owned():
                    self.fail("failed writer reopened")

    def test_prepared_frames_cannot_escape_be_repeated_or_defeat_revocation(self):
        with InferencePipe().owned() as pipe:
            fd = self.child(pipe)
            with pipe.prepare(GRANT) as delayed:
                self.assertEqual(pipe.send(HOLD), 2)
                with self.assertRaises(RuntimeError):
                    delayed(0)
            with pipe.prepare(GRANT) as escaped:
                pass
            with self.assertRaises(RuntimeError):
                escaped(0)
            with pipe.prepare(GRANT) as publish:
                self.assertEqual(publish(0), 3)
                with self.assertRaises(RuntimeError):
                    publish(0)
        self.assertEqual(self.frames(fd), [(0, 1), (0, 0), (1000, 0)])

    def test_expired_or_future_grant_never_renews_at_commit(self):
        for elapsed, wall in ((350, 1), (1, 350), (1, -1), (-1, 1)):
            with self.subTest(elapsed=elapsed, wall=wall), InferencePipe().owned() as pipe:
                fd = self.child(pipe)
                with patch.object(control.time, "monotonic_ns", side_effect=[0, elapsed * 10**6]), \
                        patch.object(control.time, "time_ns", side_effect=[10**9, 10**9 + wall * 10**6]), \
                        pipe.prepare(GRANT) as publish:
                    with self.assertRaises(TimeoutError):
                        publish(0)
                self.assertFalse(pipe.active)
                self.assertEqual(self.frames(fd), [(0, 1)])

    def test_invalid_frame_fails_closed(self):
        for duty, trim in ((1, True), (True, False), (1001, False), (0, 1), (-1, False)):
            with self.subTest(duty=duty, trim=trim), InferencePipe().owned() as pipe:
                fd = self.child(pipe)
                with self.assertRaises(ValueError):
                    pipe.send(Decision(duty, trim, "invalid"))
                self.assertFalse(pipe.active)
                self.assertEqual(self.frames(fd), [(0, 1)])

    def test_partial_write_is_terminal_without_retries_or_reused_fd(self):
        with InferencePipe().owned() as pipe:
            fd = self.child(pipe)
            send = os.write
            with patch.object(control.os, "write", side_effect=lambda w, b: send(w, b[:4])) as write:
                with self.assertRaisesRegex(OSError, "incomplete"):
                    pipe.send(GRANT, retries=4)
                self.assertEqual(pipe.sequence, 1)
                self.assertFalse(pipe.active)
                with self.assertRaises(RuntimeError):
                    pipe.send(HOLD)
                write.assert_called_once()
            self.assertRegex(os.read(fd, 4096), rb"\ANIF1 \d+ 1 0 1\nNIF1\Z")
            self.assertEqual(os.read(fd, 1), b"")

    def test_actual_backpressure_closes_pipe(self):
        with InferencePipe().owned() as pipe:
            fd = self.child(pipe)
            self.assertFalse(os.get_blocking(pipe._writer))
            with self.assertRaises(OSError):
                for _ in range(65536):
                    pipe.send(HOLD)
            self.assertFalse(pipe.active)
            with self.assertRaises(RuntimeError):
                pipe.send(GRANT)
            # Windows may return a partial write on a nonblocking byte pipe.
            # Complete records remain sequential. The consumer rejects a tail.
            data = bytearray()
            while chunk := os.read(fd, 4096):
                data.extend(chunk)
            self.assertEqual(data.count(b"\n"), pipe.sequence)

    def test_child_exit_causes_gate_to_fail_closed(self):
        with InferencePipe().owned() as pipe:
            pipe.child_started()
            gate = RequestGate(pipe, Policy())
            gate.arrive()
            self.assertTrue(gate.failed)
            self.assertFalse(pipe.active)
            self.assertEqual(gate.observe(idle).permille, 0)
            self.assertEqual(pipe.sequence, 1)

    def test_gate_grants_and_does_not_retry_a_failed_pipe_write(self):
        with InferencePipe().owned() as pipe:
            fd = self.child(pipe)
            gate = RequestGate(pipe, Policy(), clock=lambda: ms * 1_000_000)
            for ms, duty in ((0, 0), (180, 0), (360, 1000)):
                self.assertEqual(gate.observe(idle).permille, duty)
            ms = 440
            with patch.object(control.os, "write", side_effect=PermissionError) as write, \
                    patch.object(control.time, "sleep") as sleep:
                self.assertEqual(gate.observe(idle).reason, "writer-lost")
                write.assert_called_once()
                sleep.assert_not_called()
            self.assertTrue(gate.failed)
            self.assertFalse(pipe.active)
            self.assertEqual(self.frames(fd), [(0, 1), (0, 0), (0, 0), (1000, 0)])

    def test_owner_exit_invalidates_pending_grant(self):
        with InferencePipe().owned() as pipe:
            fd = self.child(pipe)
            pending = self.enterContext(pipe.prepare(GRANT))
        with patch.object(control.os, "write") as write, self.assertRaises(RuntimeError):
            pending(0)
        write.assert_not_called()
        self.assertEqual(self.frames(fd), [(0, 1)])

    def test_ingress_supersedes_a_prepared_positive_without_a_sequence_gap(self):
        entered, resume = threading.Event(), threading.Event()

        class Intercept(InferencePipe):
            @contextmanager
            def prepare(self, decision):
                with super().prepare(decision) as publish:
                    if decision.permille:
                        entered.set()
                        if not resume.wait(2):
                            raise TimeoutError("arrival blocked behind prepare")
                    yield publish

        with Intercept().owned() as pipe:
            fd = self.child(pipe)
            gate = RequestGate(pipe, Policy(), clock=lambda: ms * 1_000_000)
            for ms in (0, 180):
                self.assertEqual(gate.observe(idle).permille, 0)
            ms = 360
            decisions = []
            thread = threading.Thread(target=lambda: decisions.append(gate.observe(idle)))
            thread.start()
            try:
                self.assertTrue(entered.wait(2))
                gate.arrive()
            finally:
                resume.set()
                thread.join(3)
            self.assertFalse(thread.is_alive())
            self.assertEqual(decisions, [Decision(0, False, "superseded")])
            self.assertFalse(gate.failed)
            self.assertEqual(pipe.sequence, 4)
        self.assertEqual(self.frames(fd), [(0, 1), (0, 0), (0, 0), (0, 0)])

    def test_confirmed_idle_skips_only_the_duplicate_continuity_wait(self):
        ms = 0
        with InferencePipe().owned() as pipe:
            fd = self.child(pipe)
            gate = RequestGate(pipe, Policy(), clock=lambda: ms * 1_000_000)
            ticket = gate.arrive()[0]
            gate.end(ticket)
            self.assertEqual(gate.observe(idle), Decision(0, False, "idle-check"))
            ms = 1
            self.assertEqual(gate.observe(idle, confirmed_idle=True),
                             Decision(1000, False, "idle"))
        self.assertEqual(self.frames(fd), [(0, 1), (0, 0), (0, 0), (1000, 0)])

    def test_confirmed_idle_keeps_arrival_pressure_and_cooldown(self):
        for mode in ("arrival", "pressure", "cooldown"):
            with self.subTest(mode=mode), InferencePipe().owned() as pipe:
                gate = RequestGate(pipe, Policy(), clock=lambda: 0)
                if mode == "arrival":
                    gate.arrive()
                    action = gate.observe(idle, confirmed_idle=True)
                elif mode == "pressure":
                    def pressured():
                        return SimpleNamespace(running=0, waiting=0, prefill=False,
                                               decoding=False, ttft_ms=None, itl_ms=None,
                                               kv_fraction=.96)
                    action = gate.observe(pressured, confirmed_idle=True)
                    self.assertTrue(action.release)
                else:
                    gate._policy.deadline_ns = 100_000_000
                    action = gate.observe(idle, confirmed_idle=True)
                self.assertEqual(action.permille, 0)

    def test_confirmed_idle_positive_is_superseded_by_new_demand(self):
        entered, resume = threading.Event(), threading.Event()

        class Intercept(InferencePipe):
            @contextmanager
            def prepare(self, decision):
                with super().prepare(decision) as publish:
                    if decision.permille:
                        entered.set()
                        if not resume.wait(2):
                            raise TimeoutError("arrival blocked behind prepare")
                    yield publish

        with Intercept().owned() as pipe:
            fd = self.child(pipe)
            gate = RequestGate(pipe, Policy(), clock=lambda: 0)
            decisions = []
            thread = threading.Thread(
                target=lambda: decisions.append(gate.observe(idle, confirmed_idle=True)))
            thread.start()
            try:
                self.assertTrue(entered.wait(2))
                gate.arrive()
            finally:
                resume.set()
                thread.join(3)
            self.assertFalse(thread.is_alive())
            self.assertEqual(decisions, [Decision(0, False, "superseded")])
            self.assertFalse(gate.failed)
        self.assertEqual(self.frames(fd), [(0, 1), (0, 0)])

    def test_confirmed_idle_arrival_cannot_drop_pressure(self):
        with InferencePipe().owned() as pipe:
            fd = self.child(pipe)
            gate = RequestGate(pipe, Policy(), clock=lambda: 0)
            ticket = gate.arrive()[0]

            def sample(kv):
                return SimpleNamespace(running=0, waiting=0, prefill=False,
                                       decoding=False, ttft_ms=None, itl_ms=None,
                                       kv_fraction=kv)

            self.assertEqual(gate.observe(lambda: sample(.96), confirmed_idle=True),
                             Decision(0, True, "memory"))
            gate.end(ticket)
            self.assertEqual(gate.observe(lambda: sample(.90), confirmed_idle=True),
                             Decision(0, True, "memory"))
            self.assertTrue(gate._policy.pressure)
        self.assertEqual(self.frames(fd), [(0, 1), (0, 0), (0, 1), (0, 1)])


if __name__ == "__main__":
    unittest.main()
