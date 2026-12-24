# SPDX-License-Identifier: MIT
"""Deterministic WAKEBOUND319 contracts; no wall-clock measurements."""
import json
from pathlib import Path
import struct
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "wait307"))
from wait307 import notify_wait as legacy_notify_wait
from wake_bound319 import WakeWindow, inspect_ranks, run_window, wake_wait

IN_Q_OVERFLOW = 0x00004000


def event(wd=11, mask=1):
    return struct.pack("=iIII", wd, mask, 0, 0)


class FakeClock:
    def __init__(self):
        self.now = 0
        self.sleeps = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += round(seconds * 1e9)


class ForeignAck:
    def __init__(self):
        self.reads = 0

    def read(self, *_args):
        self.reads += 1
        raise AssertionError("foreign ACK must not be read")


class Observer:
    def __init__(self):
        self.foreign_ack = ForeignAck()
        self.tails = {11: ("0", self.foreign_ack), 12: ("1", None)}
        self.wait_calls = 0

    def wait(self, *_args):
        self.wait_calls += 1
        raise AssertionError("observer.wait must not consume another waiter's ACK")


class WakeBound319Tests(unittest.TestCase):
    def test_legacy_missing_rank_and_empty_read_counterexamples(self):
        observer = Observer()
        with self.assertRaises(StopIteration):
            legacy_notify_wait(observer, "missing", 5_000_000, clock=lambda: 0)
        status, _error = legacy_notify_wait(
            observer, "0", 5_000_000, clock=lambda: 0,
            select_fn=lambda *_args: ([11], [], []), read_fn=lambda *_args: b"")
        self.assertEqual(status, "notified")

    def test_missing_rank_falls_back_without_stop_iteration(self):
        clock = FakeClock()
        observer = Observer()
        selects = []
        status, error = wake_wait(
            observer, "missing", WakeWindow(5_000_000), clock=clock,
            select_fn=lambda *args: selects.append(args), sleep_fn=clock.sleep)
        self.assertEqual((status, error), ("fallback", "missing-rank"))
        self.assertEqual(selects, [])
        self.assertEqual(clock.sleeps, [0.005])
        self.assertEqual(clock.now, 5_000_000)

    def test_empty_read_is_not_notification(self):
        clock = FakeClock()

        def selected(*_args):
            clock.now += 1_000_000
            return [11], [], []

        status, error = wake_wait(
            Observer(), "0", WakeWindow(5_000_000), clock=clock,
            select_fn=selected, read_fn=lambda *_args: b"", sleep_fn=clock.sleep)
        self.assertEqual((status, error), ("fallback", "empty-read"))
        self.assertEqual(clock.sleeps, [0.004])
        self.assertEqual(clock.now, 5_000_000)

    def test_late_descriptor_failure_uses_only_remaining_budget(self):
        clock = FakeClock()

        def failed(*_args):
            clock.now += 4_000_000
            raise OSError("late failure")

        status, error = wake_wait(
            Observer(), "0", WakeWindow(5_000_000), clock=clock,
            select_fn=failed, sleep_fn=clock.sleep)
        self.assertEqual((status, error), ("fallback", "OSError"))
        self.assertEqual(clock.sleeps, [0.001])
        self.assertEqual(clock.now, 5_000_000)

    def test_lost_notification_ends_at_original_deadline(self):
        clock = FakeClock()
        calls = []

        def lost(*_args):
            calls.append("select")
            clock.now = 5_000_000
            return [], [], []

        window = WakeWindow(5_000_000)
        first = wake_wait(Observer(), "0", window, clock=clock,
                          select_fn=lost, sleep_fn=clock.sleep)
        second = wake_wait(Observer(), "0", window, clock=clock,
                           select_fn=lost, sleep_fn=clock.sleep)
        self.assertEqual(first, ("timeout", None))
        self.assertEqual(second, ("timeout", None))
        self.assertEqual(calls, ["select"])
        self.assertEqual(clock.sleeps, [])

    def test_ready_at_deadline_is_timeout_without_early_read(self):
        clock = FakeClock()
        reads = []

        def ready_at_deadline(*_args):
            clock.now = 5_000_000
            return [11], [], []

        status, error = wake_wait(
            Observer(), "0", WakeWindow(5_000_000), clock=clock,
            select_fn=ready_at_deadline,
            read_fn=lambda *args: reads.append(args), sleep_fn=clock.sleep)
        self.assertEqual((status, error), ("timeout", None))
        self.assertEqual(reads, [])
        self.assertEqual(clock.sleeps, [])

    def test_one_early_exit_survives_rank_change_and_event_batch(self):
        clock = FakeClock()
        observer = Observer()
        calls = []

        def selected(*_args):
            calls.append("select")
            clock.now += 1_000_000
            return [11], [], []

        def read(_fd, _size):
            calls.append("read")
            return event() * 12

        window = WakeWindow(5_000_000)
        first = wake_wait(observer, "0", window, clock=clock,
                          select_fn=selected, read_fn=read, sleep_fn=clock.sleep)
        second = wake_wait(observer, "1", window, clock=clock,
                           select_fn=selected, read_fn=read, sleep_fn=clock.sleep)
        self.assertEqual(first, ("notified", None))
        self.assertEqual(second, ("exited", None))
        self.assertEqual(calls, ["select", "read"])
        self.assertEqual(clock.sleeps, [])
        self.assertEqual(observer.wait_calls, 0)
        self.assertEqual(observer.foreign_ack.reads, 0)

    def test_overflow_and_malformed_events_close_early_path(self):
        for name, raw in (("queue-overflow", event(wd=-1, mask=IN_Q_OVERFLOW)),
                          ("malformed-event", b"short")):
            with self.subTest(name=name):
                clock = FakeClock()
                status, error = wake_wait(
                    Observer(), "0", WakeWindow(5_000_000), clock=clock,
                    select_fn=lambda *_args: ([11], [], []),
                    read_fn=lambda *_args: raw, sleep_fn=clock.sleep)
                self.assertEqual((status, error), ("fallback", name))
                self.assertEqual(clock.sleeps, [0.005])

    def test_second_stalled_pass_sleeps_remainder_without_rearm(self):
        clock = FakeClock()
        selects = []
        rank_results = iter((False, False))
        controls = {"ready": 0, "current": 0}

        def selected(*_args):
            selects.append("select")
            clock.now += 1_000_000
            return [11], [], []

        def control(name):
            controls[name] += 1
            return True

        result = run_window(
            WakeWindow(5_000_000), Observer(), lambda: "0",
            lambda: next(rank_results), ready=lambda: control("ready"),
            current=lambda: control("current"), stop=lambda: False,
            revoked=lambda: False, clock=clock, select_fn=selected,
            read_fn=lambda *_args: event() * 8, sleep_fn=clock.sleep)
        self.assertEqual(result["status"], "stalled")
        self.assertEqual(result["wake"], "notified")
        self.assertEqual(result["passes"], ["stalled", "stalled"])
        self.assertEqual(selects, ["select"])
        self.assertEqual(controls, {"ready": 2, "current": 2})
        self.assertEqual(clock.sleeps, [0.004])
        self.assertEqual(clock.now, 5_000_000)

    def test_rank_gate_checks_four_ranks_and_two_samples(self):
        paths = ("0", "1", "2", "3")
        raw = {path: b"PREFIX\nSAMPLE 1\nSAMPLE 2\n" for path in paths}
        raw["1"] = b"PREFIX\nSAMPLE 1\n"
        reads = []

        def parse(value):
            if not value.startswith(b"PREFIX\n"):
                raise ValueError("prefix mismatch")
            return value

        def advance(parser, _prior, value, _edge):
            return (None, None, None, None, parser(value).count(b"SAMPLE "))

        ready, stalled, complete = inspect_ranks(
            paths, 1005, {}, {}, parse=parse, advance=advance,
            read=lambda path: reads.append(path) or raw[path])
        self.assertFalse(ready)
        self.assertEqual(stalled, "1")
        self.assertEqual(reads, list(paths))
        self.assertTrue(all(complete.values()))

    def test_unterminated_tail_waits_for_lf(self):
        paths = ("0", "1", "2", "3")
        raw = {path: b"PREFIX\nSAMPLE 1\nSAMPLE 2\n" for path in paths}
        raw["3"] += b"SAMPLE 3"
        prior = {}
        complete = {}

        def advance(parser, _prior, value, _edge):
            return (None, None, None, None, parser(value).count(b"SAMPLE "))

        def parse(value):
            return value

        first = inspect_ranks(paths, 1005, prior, complete, parse=parse,
                              advance=advance, read=lambda path: raw[path])
        self.assertEqual(first[:2], (False, "3"))
        self.assertFalse(complete["3"])
        raw["3"] += b"\n"
        second = inspect_ranks(paths, 1005, prior, complete, parse=parse,
                               advance=advance, read=lambda path: raw[path])
        self.assertEqual(second[:2], (True, None))
        self.assertTrue(all(second[2].values()))

    def test_prefix_failure_is_not_hidden_by_notification_path(self):
        paths = ("0", "1", "2", "3")

        def parse(value):
            if not value.startswith(b"EXPECTED\n"):
                raise ValueError("prefix mismatch")
            return value

        with self.assertRaisesRegex(ValueError, "prefix mismatch"):
            inspect_ranks(paths, 1005, {}, {}, parse=parse,
                          advance=lambda parser, _prior, value, _edge: parser(value),
                          read=lambda _path: b"CHANGED\n")

    def test_stop_and_revoke_rechecked_without_observer_or_ack(self):
        for terminal in ("stop", "revoked"):
            with self.subTest(terminal=terminal):
                observer = Observer()
                controls = []
                ranks = []

                def flag(name):
                    controls.append(name)
                    return name == terminal

                result = run_window(
                    WakeWindow(5_000_000), observer, lambda: "0",
                    lambda: ranks.append("rank"), ready=lambda: flag("ready") or True,
                    current=lambda: flag("current") or True, stop=lambda: flag("stop"),
                    revoked=lambda: flag("revoked"), clock=FakeClock(),
                    select_fn=lambda *_args: self.fail("select after terminal control"))
                self.assertEqual(result["status"], terminal)
                self.assertEqual(controls, ["ready", "current", "stop", "revoked"])
                self.assertEqual(ranks, [])
                self.assertEqual(observer.wait_calls, 0)

    def test_report_preserves_unmeasured_scope(self):
        report = json.loads((HERE.parents[3] / "reports" / "wake-bound319-20261224.json")
                            .read_text(encoding="utf-8"))
        self.assertEqual(report["schema"], "wake_bound319.v1")
        self.assertEqual(report["task_id"], "NEURO-WAKEBOUND319-20261224")
        self.assertFalse(report["performance_measured"])
        self.assertFalse(report["working_path_changed"])
        self.assertEqual(report["base_commit"],
                         "65e946976ddc8017235e635c5e41e48c4ddfbf5b")
        self.assertIn("one_early_exit_per_absolute_window", report["contracts"])
        self.assertIn("lf_terminated_samples", report["contracts"])


if __name__ == "__main__":
    unittest.main()
