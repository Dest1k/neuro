# SPDX-License-Identifier: MIT
"""Replay only the two HOLD methods of pinned B54, without a guest or GPU."""
import ast
from hashlib import sha256
import os
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import fence288


B54 = os.environ.get("WINDOW238_B54")
PIN = "6bac7c87f67f6b24a6e9922fa8688b46b567df898b833bad015a8e1f3123ed97"
RANKS = ("0", "1", "2", "3")


def methods(source):
    worker, = [node for node in ast.parse(source).body
               if isinstance(node, ast.ClassDef) and node.name == "Worker"]
    body = [node for node in worker.body
            if isinstance(node, ast.FunctionDef) and node.name in ("pause", "still")]
    return compile(ast.Module(body, []), "<cpu-only>", "exec")


def need(condition, reason):
    if not condition:
        raise RuntimeError(reason)


@unittest.skipUnless(B54, "set WINDOW238_B54 to the pinned B54 directory")
class Fence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        raw = (Path(B54) / "release/worker25.py").read_bytes()
        if sha256(raw).hexdigest() != PIN:
            raise ValueError("unexpected B54 worker")
        source = raw.decode()
        cls.original = methods(source)
        cls.instrumented = methods(fence288.worker(source))

    def replay(self, code, failure=None, at=0):
        events = []
        requests = ("right", "left")
        control = NS(_plan=set(requests), _bodies=set())

        # Only simulated work advances time. Extra clock reads have no effect.
        def clock():
            return len(events) * 1000

        class Lock:
            def __init__(self, name):
                self.name = name

            def __enter__(self):
                events.append(("enter", self.name))

            def __exit__(self, *exc):
                events.append(("exit", self.name))

        def check_group(tickets):
            events.append(("group", tuple(t.epoch for t in tickets)))
            if index == at and failure == "group":
                raise RuntimeError("group denied")

        class Bridge:
            def __init__(self, hold, gate, observer, frames, outputs, generations, ready, ranks):
                self.trace = {}
                self.reads = {k: dict(ack_ns=clock()) for k in ranks}
                self.ticket = NS(epoch=(61, 75)[index], request_in_ns=clock())

            def __call__(self, t100, until):
                events.append(("bridge", t100, until))
                hold.tickets.append(self.ticket)
                hold.remaining -= 1
                return True

            def current(self, now, bt):
                events.append(("current", now, bt))
                return not (index == at and failure == "expired" and w.state == "fenced")

        def progress(rank, _):
            events.append(("progress", rank))
            # Only the first request needs a second progress pass.
            count = 1 if index == 0 and "sleep" not in events else 2
            return [(clock(), 0, 0)] * count

        def sleep(_):
            self.assertNotIn("sleep", events)
            events.append("sleep")

        env = dict(clock=clock, need=need, RANKS=RANKS, time=NS(sleep=sleep),
                   read_output=lambda rank: rank)
        exec(code, env)
        channel = NS(lock=Lock("channel"), _control=control)
        hold = NS(remaining=2, tickets=[], _serial_phases=channel)
        lib = NS(gpu0_bridge=NS(After100=Bridge, boot=lambda: clock() + 10**9),
                 verify_fleet_window=NS(_progress=progress))
        w = NS(lock=Lock("worker"), state="warmup", hold=hold, pending_by_rid={},
               lib=lib, gate=NS(check_group=check_group), observer=None, frames=[{}],
               outputs={k: k for k in RANKS}, report=dict(drain_generations=[]),
               phases=[{}], fence288=[], _ready=lambda: events.append("ready"),
               _audit=lambda: events.append("audit"),
               record=lambda name, **kwargs: events.append(name))
        for index, rid in enumerate(requests):
            self.assertIs(env["pause"](w, clock(), 10**8, rid), True)
            self.assertEqual(w.state, "fenced")
            control._bodies.add(rid)
            mark = w.report if index == 0 else w.report["second"]
            if failure and index == at:
                reason = "group denied" if failure == "group" else "expired permission"
                with self.assertRaisesRegex(RuntimeError, reason):
                    env["still"](w, rid)
                self.assertEqual(w.state, "fenced")
                self.assertNotIn("handoff_perf_ns", mark)
                self.assertNotIn("handoff_boot_ns", mark)
                if len(w.fence288) > index:
                    self.assertLess(len(w.fence288[index].get("still", ())), 8)
                break
            self.assertIs(env["still"](w, rid), True)
            self.assertEqual(w.state, "body")
            self.assertIn("handoff_perf_ns", mark)
        return (events, w.report, w.phases, w.pending_by_rid), w.fence288

    def test_two_handoffs(self):
        baseline, _ = self.replay(self.original)
        observed, rows = self.replay(self.instrumented)
        self.assertEqual(observed, baseline)
        self.assertIsInstance(rows, list)
        self.assertEqual(len(rows), 2)
        report = observed[1]
        stamps = []
        for row, epoch, loops, mark in zip(rows, (61, 75), (2, 1),
                                           (report, report["second"]), strict=True):
            self.assertIsInstance(row, dict)
            self.assertEqual(row["epoch"], epoch)
            self.assertEqual(row["loops"], loops)
            self.assertGreater(row["ready_ns"], 0)
            for key, length in (("pause", 10), ("still", 8)):
                self.assertIsInstance(row[key], (list, tuple))
                self.assertEqual(len(row[key]), length)
                stamps.extend(row[key])
            self.assertEqual(row["still"][-1], mark["handoff_perf_ns"])
            pause = row["pause"]
            self.assertEqual(row["ready_ns"], loops * (pause[5] - pause[4]))
        self.assertEqual(stamps, sorted(stamps))

    def test_refusals_do_not_handoff(self):
        for reason in ("group", "expired"):
            for index in (0, 1):
                with self.subTest(reason=reason, index=index):
                    baseline, _ = self.replay(self.original, reason, index)
                    observed, _ = self.replay(self.instrumented, reason, index)
                    self.assertEqual(observed, baseline)


if __name__ == "__main__":
    unittest.main()
