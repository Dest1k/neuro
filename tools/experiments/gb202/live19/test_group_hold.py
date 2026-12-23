"""One real C++ gate, simulated compute, one publisher. No HTTP, GPU or model."""
from contextlib import ExitStack
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
from time import perf_counter_ns as now
from types import SimpleNamespace
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[2])]
from drain_observation import observe
from fleet_drain import _commands, _record_bytes
from gpu0_bridge import After100, boot
from group_hold import GroupHold
from hold_suffix import check_suffix
from inference_control import Decision, InferencePipe, Policy, RequestGate
from test_client_hold import signal
import test_cohort80 as clients

worker = None


def idle_telemetry():
    return SimpleNamespace(running=0, waiting=0, prefill=False, decoding=False,
                           ttft_ms=None, itl_ms=None, kv_fraction=.3)


class Cohort(unittest.TestCase):
    def test_suffix(self):
        cmds = {3: (10, 11, 0), 4: (11, 13, 0), 5: (14, 14, 0)}
        counts = dict.fromkeys(cmds, 61440)
        self.assertTrue(check_suffix(cmds, counts, 3, 5, 61440))
        for c, s, last in ((cmds, counts, 10**17), (cmds, {3: 61440, 5: 61440}, 5),
                           (cmds, {**counts, 4: 0}, 5), ({**cmds, 4: (10, 13, 0)}, counts, 5),
                           ({**cmds, 4: (12, 12, 1)}, counts, 5),
                           ({**cmds, 4: (12, 12, False)}, counts, 5)):
            with self.assertRaises(ValueError):
                check_suffix(c, s, 3, last, 61440)

    def test_common_idle_requires_empty_cohort(self):
        published = []

        def publish(action, epoch, sample):
            published.append((action, epoch))

        gate = RequestGate(publish, Policy())
        first, second = gate.arrive(2)
        gate.end(first)
        mark = len(published)
        action = gate.observe(idle_telemetry, confirmed_idle=True)
        self.assertEqual(action.permille, 0)
        self.assertTrue(all(a.permille == 0 for a, _ in published[mark:]))

        gate.end(second)
        mark = len(published)
        read_called = []

        def read():
            read_called.append(True)
            gate.arrive()
            return idle_telemetry()

        action = gate.observe(read, confirmed_idle=True)
        self.assertEqual(action, Decision(0, False, "superseded"))
        self.assertEqual(read_called, [True])
        self.assertTrue(all(a.permille == 0 for a, _ in published[mark:]))

    def verify(self, count, fault=None, *, overlap=True):
        if not worker:
            self.skipTest("pass the compiled CPU worker as argument")
        with ExitStack() as stack:
            path = Path(stack.enter_context(tempfile.TemporaryDirectory())) / "output"
            out = stack.enter_context(path.open("xb", buffering=0))
            pipe = stack.enter_context(InferencePipe().owned())
            generation = secrets.token_hex(16)
            proc = stack.enter_context(subprocess.Popen(
                [worker, generation, str(count)], stdin=pipe.reader, stdout=out,
                stderr=subprocess.PIPE, bufsize=0))
            pipe.child_started()
            stack.callback(lambda: proc.kill() if proc.poll() is None else None)
            signal(proc, b"ready\n")
            frames, outputs, generations = [], {"0": path}, {"0": generation}
            observer = stack.enter_context(observe(outputs))

            def publish(action, epoch, sample):
                start = now()
                seq = pipe.send(action)
                end = now()
                frames.append(dict(start_ns=start, end_ns=end, writes={"0": [start, end]},
                                   sequences={"0": seq}, duty=[action.permille], epoch=epoch))

            gate = RequestGate(publish, Policy())
            publish(Decision(1000, False, "test"), 0, None)
            signal(proc, b"issued\n")
            hold = GroupHold(count)
            tickets = {}
            plan = clients.make_plan(count)

            def confirm(rid):
                n = len(tickets)

                def healthy():
                    return proc.poll() is None and not (fault == "revoked" and n)

                bridge = After100(hold, gate, observer, frames, outputs, generations, healthy)
                if n and fault == "generation":
                    generations["0"] = "0"*32
                if n and fault == "mutation":
                    frames[-1]["epoch"] = 999
                if n and fault == "failed":
                    gate.failed = True
                stamp = boot()
                self.assertTrue(bridge(stamp, stamp + 1_000_000_000))
                self.assertTrue(bridge.current(now(), boot()))
                self.assertEqual(bridge.reads["0"]["tiles"], 61440)
                self.assertEqual(bridge.ticket.epoch, n+1)
                tickets[rid] = bridge.ticket
                return True

            def resume(phases):
                self.assertEqual(phases.step(), "settled")
                self.assertEqual(list(tickets), [e["rid"] for e in plan])
                self.assertEqual(hold.remaining, 0)
                for ticket in reversed(tickets.values()):
                    gate.end(ticket)
                self.assertTrue(all(f["duty"] == [0] for f in frames[1:]))
                mark = len(frames)
                action = gate.observe(idle_telemetry, confirmed_idle=True)
                self.assertEqual(action, Decision(1000, False, "idle"))
                self.assertEqual(len(frames), mark + 1)
                self.assertEqual(frames[-1]["duty"], [1000])
                self.assertEqual(frames[-1]["epoch"], tickets[plan[-1]["rid"]].epoch)

            run = clients.Cohort80().run_group
            if fault:
                def delivery(entry, base):
                    last = plan[0] if overlap else plan[-1]
                    failed = fault == "delivery" and entry["rid"] == last["rid"]
                    return clients.report(entry, base, ok=not failed)

                with self.assertRaises((ValueError, RuntimeError)):
                    run(plan, overlap, confirm=confirm, on_settled=resume, reporter=delivery)
                if fault == "delivery":
                    self.assertEqual(len(tickets), count)
                else:
                    self.assertTrue(hold.failed)
                self.assertTrue(all(f["duty"] == [0] for f in frames[1:]))
                return
            run(plan, overlap, confirm=confirm, on_settled=resume)
            signal(proc, b"issued\n")
            self.assertEqual(proc.wait(timeout=2), 0)
            events, snapshots = _record_bytes(path.read_bytes(), _commands(frames, 0, "0"),
                                               generation=generation)
            self.assertEqual(len(events), count+2)
            self.assertEqual(snapshots, {1: 0, **dict.fromkeys(range(3, count + 3), 61440)})

    def test_cohorts(self):
        for count in (1, 2, 8):
            for overlap in (False, True):
                with self.subTest(count=count, overlap=overlap):
                    self.verify(count, overlap=overlap)

    def test_delivery_failure_keeps_hold(self):
        for overlap in (False, True):
            with self.subTest(overlap=overlap):
                self.verify(2, "delivery", overlap=overlap)

    def test_lost_hold(self):
        for fault in ("generation", "mutation", "revoked", "failed"):
            with self.subTest(fault=fault):
                self.verify(2, fault)


if __name__ == "__main__":
    worker = sys.argv.pop(1)
    unittest.main()
