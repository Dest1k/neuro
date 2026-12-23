"""Deterministic CPU checks for inference admission before GPU qualification."""
import sys
import threading
from unittest.mock import patch
from contextlib import contextmanager
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import inference_control as control


def sample(running=0, **changes):
    fields = dict(running=running, waiting=0, prefill=False, decoding=bool(running),
                  ttft_ms=None, itl_ms=5 if running else None, kv_fraction=.42)
    fields.update(changes)
    return SimpleNamespace(**fields)


class RequestTests(unittest.TestCase):
    def test_metrics_alone_cannot_disambiguate_first_payload_of_b(self):
        p = control.Policy(itl_ms=10)
        rates = [p.update(now=i * .08, **vars(sample(1 + int(i >= 3), prefill=i == 3))).permille
                 for i in range(11)]
        self.assertEqual(rates[3:], [0] * 8)

    def setUp(self):
        self.now = 0
        self.actions = []

    def make(self, decode=False):
        def publish(action, epoch, snap):
            self.actions.append((self.now, epoch, action))
        return control.RequestGate(publish, control.Policy(itl_ms=10), decode=decode,
                                   clock=lambda: self.now * 1_000_000)

    def step(self, gate, ms, snap=None):
        self.now = ms
        return gate.observe(lambda: snap or sample()).permille

    def idle(self, gate, ms=0):
        self.assertEqual([self.step(gate, ms + t) for t in (0, 170, 349, 351)], [0, 0, 0, 1000])

    def test_end_group_matches_held_individual_ends(self):
        for size in range(1, 9):
            gate, control_gate = self.make(), self.make()
            tickets = [gate.arrive()[0] for _ in range(size)]
            reference = [control_gate.arrive()[0] for _ in range(size)]
            for g, first in ((gate, tickets[0]), (control_gate, reference[0])):
                g.payload(first)
                g._policy.pressure = True
                g._policy.next_probe_ns = 42
            mark = len(self.actions)
            before = gate._revision
            gate.check_group(tickets)
            self.assertEqual(gate._revision, before)
            self.assertEqual(gate._open, set(tickets))
            gate.end_group(tickets[::-1])
            for handle in reference:
                control_gate.end(handle)
            self.assertEqual(len(self.actions), mark)
            self.assertEqual(gate._revision, control_gate._revision)
            self.assertEqual(gate._epoch, size)
            self.assertFalse(gate._open or gate._pending)
            self.assertEqual(vars(gate._policy), vars(control_gate._policy))
            self.assertTrue(gate._policy.pressure)
            with self.assertRaises(ValueError):
                gate.end_group(tickets)

    def test_end_group_rejects_without_partial_close(self):
        gate = self.make()
        a, b = gate.arrive(2)
        foreign = self.make().arrive(2)[1]

        def state():
            return (gate._revision, gate._epoch, gate._open.copy(), gate._pending.copy(),
                    gate._uncertain.copy(), vars(gate._policy).copy(), len(self.actions))

        def reject(tickets):
            before = state()
            with self.assertRaises(ValueError):
                gate.check_group(tickets)
            self.assertEqual(state(), before)
            with self.assertRaises(ValueError):
                gate.end_group(tickets)
            self.assertEqual(state(), before)

        for invalid in (None, (), (a,), (b, b), (a, foreign), (a, []), (a,) * 9):
            reject(invalid)
        gate._policy.duty = 100
        reject((a, b))
        gate._policy.duty = 0
        gate.disconnected(a)
        reject((a, b))
        gate = self.make()
        group = gate.arrive()
        gate.lost()
        reject(group)

    def test_end_group_invalidates_inflight_idle_and_late_arrival(self):
        gate = self.make()
        tickets = gate.arrive(2)

        def old_read():
            gate.end_group(tickets)
            return sample()

        old = gate.observe(old_read, confirmed_idle=True)
        self.assertEqual(old, control.Decision(0, False, "superseded"))

        def new_read():
            gate.arrive()
            return sample()

        new = gate.observe(new_read, confirmed_idle=True)
        self.assertEqual(new, control.Decision(0, False, "superseded"))
        self.assertTrue(all(action.permille == 0 for _, _, action in self.actions))

    def test_two_streams_and_late_duplicate_events(self):
        gate = self.make(True)
        a, = gate.arrive()
        gate.payload(a)
        for t in (0, 80, 160):
            rate = self.step(gate, t, sample(1))
        self.assertGreater(rate, 0)
        self.now = 240
        b, = gate.arrive()
        self.assertEqual(self.actions[-1][2].permille, 0)
        self.assertNotEqual(a.epoch, b.epoch)
        for t in range(240, 880, 80):
            self.assertEqual(self.step(gate, t, sample(2, prefill=t == 240)), 0)
        self.now = 880
        gate.payload(a)  # A cannot clear B.
        self.assertEqual(self.step(gate, 880, sample(2)), 0)
        gate.payload(b)
        gate.payload(b)
        for t in (960, 1040, 1120, 1200):
            rate = self.step(gate, t, sample(2))
        self.assertGreater(rate, 0)
        gate.end(a)
        gate.end(a)
        c, = gate.arrive()
        gate.payload(a)
        self.assertEqual(self.step(gate, 1500, sample(2)), 0)
        gate.end(b)
        gate.end(c)
        self.idle(gate, 1550)

    def test_idle_only_timeout_and_source_loss(self):
        gate = self.make()
        self.idle(gate)
        a, b = gate.arrive(2)
        gate.payload(a)
        gate.payload(b)
        for t in (440, 660, 880):
            self.assertEqual(self.step(gate, t, sample(2)), 0)
        gate.end(a)
        gate.disconnected(b)
        for t in (990, 1150, 1350, 1550):
            self.assertEqual(self.step(gate, t), 0)
        gate.end(b)
        self.idle(gate, 1600)
        gate.lost()
        self.assertEqual(self.actions[-1][2].permille, 0)
        for t in (2200, 2400, 2600):
            self.assertEqual(self.step(gate, t), 0)

    def test_stalled_scrape_does_not_block_revoke_or_reopen_after_aba(self):
        with TemporaryDirectory() as d:
            path = Path(d) / "permit"
            with control.Writer(path).owned() as writer:
                gate = control.RequestGate(lambda action, *_: writer.send(action), control.Policy(),
                                           clock=lambda: self.now * 1_000_000)
                self.idle(gate)
                self.assertEqual(path.read_bytes().split()[3], b"1000")
                entered, release = threading.Event(), threading.Event()

                def blocked():
                    entered.set()
                    release.wait(3)
                    return sample()

                t = threading.Thread(target=gate.observe, args=(blocked,))
                t.start()
                try:
                    self.assertTrue(entered.wait(2))
                    start = time.monotonic()
                    a, = gate.arrive()
                    self.assertLess(time.monotonic() - start, 1)
                    self.assertEqual(path.read_bytes().split()[3], b"0")
                    revocation = path.read_bytes()
                    gate.end(a)
                finally:
                    release.set()
                    t.join(2)
                self.assertFalse(t.is_alive())
                self.assertEqual(path.read_bytes(), revocation)
                self.idle(gate, 500)

    def test_lost_writer_does_not_raise_to_caller_or_restore_positive(self):
        class Sink:
            failed = True

            def __call__(s, action, *_):
                if s.failed:
                    raise OSError("no output")
                self.assertEqual(action.permille, 0)
        sink = Sink()
        g = control.RequestGate(sink, control.Policy(), clock=lambda: self.now * 1_000_000)
        t, = g.arrive()
        self.assertTrue(g.failed)
        sink.failed = False
        g.end(t)
        for n in range(7):
            self.assertEqual(self.step(g, n * 100), 0)

    def test_pressure_on_partial_end_during_scrape(self):
        g = self.make(True)
        a, b = g.arrive(2)
        g.payload(a)
        g.payload(b)
        for t in (0, 160, 320, 480):
            self.step(g, t, sample(2))
        self.assertGreater(self.actions[-1][2].permille, 0)
        self.now = 560

        def finishing():
            g.end(a)
            self.assertEqual(self.actions[-1][2].permille, 0)
            return sample(1, kv_fraction=.98)
        self.assertTrue(g.observe(finishing).release)
        for t in (640, 800, 960):
            self.assertEqual(self.step(g, t, sample(1, kv_fraction=.92)), 0)
            self.assertTrue(self.actions[-1][2].release)
        self.assertGreater(self.step(g, 1200, sample(1)), 0)

    def test_latency_penalty_even_when_waiting_or_cohort_changes(self):
        for concurrent in (False, True):
            g = self.make(True)
            a, b = g.arrive(2)
            g.payload(a)
            g.payload(b)
            for t in (0, 160, 320):
                self.step(g, t, sample(2))
            self.now = 350
            if concurrent:
                def finish():
                    g.end(a)
                    return sample(1, itl_ms=24)
                g.observe(finish)
            else:
                self.step(g, 350, sample(2, itl_ms=24, waiting=1))
            for t in range(500, 3300, 200):
                self.assertEqual(self.step(g, t, sample(1 if concurrent else 2)), 0)

    def test_raise_or_revoke_on_unexpected_sampler_error(self):
        g = self.make()
        self.idle(g)
        def fail():
            raise RuntimeError("signal lost")
        self.assertEqual(g.observe(fail).permille, 0)
        self.assertTrue(self.actions[-1][2].release)
        with self.assertRaises((ValueError, TypeError)):
            g.observe(lambda: sample(running=True), raise_on_error=True)
        self.assertTrue(g.failed)
        self.assertEqual(self.actions[-1][2].permille, 0)

    def test_prepared_positive_cannot_delay_or_reverse_a_new_hold(self):
        with TemporaryDirectory() as d:
            path = Path(d) / "state"
            with control.Writer(path).owned() as writer:
                g = control.RequestGate(writer, control.Policy(), clock=lambda: self.now * 1_000_000)
                self.idle(g)
                entered, release = threading.Event(), threading.Event()
                original = writer.prepare

                @contextmanager
                def stage(action):
                    with original(action) as commit:
                        if action.permille:
                            entered.set()
                            release.wait(3)
                        yield commit

                with patch.object(writer, "prepare", stage):
                    t = threading.Thread(target=g.observe, args=(sample,))
                    t.start()
                    try:
                        self.assertTrue(entered.wait(2))
                        start = time.monotonic()
                        g.arrive()
                        self.assertLess(time.monotonic() - start, 1)
                        self.assertEqual(path.read_bytes().split()[3], b"0")
                        current = path.read_bytes()
                    finally:
                        release.set()
                        t.join(2)
                self.assertFalse(t.is_alive())
                self.assertFalse(g.failed)
                self.assertEqual(path.read_bytes(), current)
                self.assertFalse(list(path.parent.glob(".nif-*")))

    def test_new_request_wins_during_transient_positive_rename_failure(self):
        with TemporaryDirectory() as d:
            path = Path(d) / "state"
            with control.Writer(path).owned() as writer:
                g = control.RequestGate(writer, control.Policy(), clock=lambda: self.now * 1_000_000)
                self.idle(g)
                replace = control.os.replace
                attempts = []

                def deny_once(tmp, target):
                    attempts.append(Path(tmp).read_bytes().split()[3])
                    if len(attempts) == 1:
                        raise PermissionError()
                    replace(tmp, target)

                with patch.object(control.os, "replace", deny_once), patch.object(
                        control.time, "sleep", side_effect=lambda _: g.arrive()):
                    self.assertEqual(self.step(g, 440), 0)
                self.assertEqual(attempts, [b"1000", b"0"])
                self.assertFalse(g.failed)
                self.assertEqual(path.read_bytes().split()[3], b"0")

    @unittest.skipUnless(sys.platform == "win32", "Windows worker file sharing")
    def test_windows_rename_while_worker_owns_a_shared_reader(self):
        import msvcrt
        import os
        with TemporaryDirectory() as d:
            path = Path(d) / "state"
            with control.Writer(path).owned() as writer:
                for i in range(75):
                    handle = control._create(str(path), 0x80000000, 7, None, 3, 0, None)
                    fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
                    with os.fdopen(fd, "rb") as current:
                        old = current.read()
                        duty = 1000 if i % 2 == 0 else 0
                        seq = writer.send(control.Decision(duty, False, "test"), retries=0)
                        current.seek(0)
                        self.assertEqual(current.read(), old)
                        self.assertEqual(list(map(int, path.read_bytes().split()[2:4])), [seq, duty])

    def test_failed_rename_revokes_own_positive_and_never_retries_in_ingress(self):
        with TemporaryDirectory() as d:
            path = Path(d) / "state"
            with control.Writer(path).owned() as writer:
                g = control.RequestGate(writer, control.Policy(), clock=lambda: self.now * 1_000_000)
                self.idle(g)
                with patch.object(control.os, "replace", side_effect=PermissionError) as replace:
                    g.arrive()
                self.assertEqual(replace.call_count, 1)
                self.assertTrue(g.failed)
                self.assertFalse(path.exists())

    def test_metric_errors_and_pressure_force_fresh_idle(self):
        g = self.make()
        self.idle(g)
        self.assertEqual(g.observe(lambda: sample(kv_fraction=.97)).permille, 0)
        self.assertEqual(self.step(g, 440, sample(kv_fraction=.89)), 0)
        self.idle(g, 500)
        def slow():
            self.now += 210
            return sample()
        self.assertEqual(g.observe(slow).permille, 0)
        self.idle(g, 1100)
        self.assertEqual(g.observe(lambda: (_ for _ in ()).throw(OSError("offline"))).permille, 0)
        self.idle(g, 1600)


if __name__ == "__main__":
    unittest.main()
