"""One real C++ gate, simulated compute, one publisher. No HTTP, GPU or model."""
from contextlib import ExitStack
from hashlib import sha256
from pathlib import Path
from threading import RLock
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
from window_budget import ARCHIVE
from control_witness import CohortPlan

worker = None
SERIAL_ERRORS = {
    "no-interim": "clock bracket",
    "early-end": "incomplete or foreign ticket group",
    "late-end": "incomplete or foreign ticket group",
    "extra": "incomplete or foreign ticket group",
    "lost": "group is not safely held",
    "expired-marker": "revoked before write",
    "replaced": "stale HOLD before write",
    "short": "incomplete body write",
    "broken": "response break",
    "wrong-rid": "wrong client report",
}


def idle_telemetry():
    return SimpleNamespace(running=0, waiting=0, prefill=False, decoding=False,
                           ttft_ms=None, itl_ms=None, kv_fraction=.3)


class Cohort(unittest.TestCase):
    def test_resume_renewals(self):
        # B19 reached the first grant. The next publication, 48 ms later,
        # used the ordinary cold idle filter even though the group was closed.
        for case in ("first-only", "steady", "arrival", "lost", "pressure", "gap"):
            with self.subTest(case=case):
                ns, writes = 1_000_000_000, []

                def publish(action, epoch, sample):
                    if action.permille:
                        self.assertEqual((epoch, gate._revision), version)
                    writes.append(action)

                gate = RequestGate(publish, Policy(), clock=lambda: ns)
                hold = GroupHold(2)
                hold.source = (gate, None, [])
                hold._serial_phases = SimpleNamespace(phase="settled", lock=RLock())
                for _ in range(2):
                    ticket, = gate.arrive()
                    hold.tickets += (ticket,)
                    hold.epoch = ticket.epoch
                    hold.remaining -= 1
                    gate.payload(ticket)
                version = hold.close_serial()
                self.assertEqual(gate.observe(idle_telemetry, confirmed_idle=True).permille, 1000)
                ns += 350_000_000 if case == "gap" else 48_346_440
                if case == "arrival":
                    gate.arrive()
                if case == "lost":
                    gate.lost()

                def sample():
                    reading = idle_telemetry()
                    if case == "pressure":
                        reading.kv_fraction = .96
                    return reading

                action = gate.observe(sample, confirmed_idle=case != "first-only")
                if case == "steady":
                    for _ in range(9):
                        ns += 45_000_000
                        gate.observe(sample, confirmed_idle=True)
                    self.assertEqual([x.permille for x in writes], [0, 0] + [1000]*11)
                else:
                    self.assertEqual(action.permille, 0)
                    if case == "first-only":
                        self.assertEqual(action.reason, "idle-check")

    def test_serial_close_races(self):
        for fault in ("pending", "during", "intervening", "fresh"):
            with self.subTest(fault=fault):
                writes = []
                gate = RequestGate(lambda d, e, s: writes.append(d.permille), Policy())
                hold = GroupHold(2)
                hold.source = (gate, None, [])
                hold._serial_phases = SimpleNamespace(phase="settled", lock=RLock())
                for i in range(2):
                    ticket, = gate.arrive()
                    hold.tickets += (ticket,)
                    hold.epoch = ticket.epoch
                    hold.remaining -= 1
                    if not i or fault != "pending":
                        gate.payload(ticket)

                if fault == "during":
                    end_group = gate.end_group

                    def end_then_arrive(tickets):
                        end_group(tickets)
                        gate.arrive()
                    gate.end_group = end_then_arrive
                elif fault == "intervening":
                    gate.end(gate.arrive()[0])

                if fault == "fresh":
                    hold.close_serial()

                    def interrupted_read():
                        gate.arrive()
                        return idle_telemetry()
                    action = gate.observe(interrupted_read, confirmed_idle=True)
                    self.assertEqual(action, Decision(0, False, "superseded"))
                else:
                    with self.assertRaises(ValueError):
                        hold.close_serial()
                    if fault != "during":
                        self.assertEqual(gate._open, set(hold.tickets))
                self.assertTrue(gate._open)
                self.assertTrue(writes and not any(writes))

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

    def serial_pair(self, plan, hold, args, tickets, fault):
        gate, _, frames, _, _ = args
        feed, slot = clients.Feed(), clients.ControlSlot()
        adm = feed.admission
        phases = clients.Phases(clients.PID, clients.GEN, feed, window=ARCHIVE, prepared=feed(), cohort_plan=plan)
        self.assertEqual(feed.close(phases), "idle")
        idle = phases.isolated
        phases.step("headers", (clients.PID, clients.GEN, idle["at"], idle["unknown"]))
        frozen = CohortPlan(plan)
        writes = []
        for i, entry in enumerate(plan):
            rid, body = entry["rid"], f"body-{i}".encode()

            def match(interval, revision):
                if interval == feed.interval and revision == idle["revision"]:
                    return slot.serial_match(adm, interval, frozen, rid.encode("ascii"), binding)

            stamp = boot()
            binding = (feed.interval, stamp + 3_000_000_000,
                       sha256(body).hexdigest().encode("ascii"), rid.encode("ascii"))
            token, refusal = slot.decide(adm, lambda: (feed.interval, b"503"),
                                         pending=feed.pending, match=match)
            self.assertIsNone(refusal)
            self.assertIs(slot.spent[rid.encode("ascii")], token)
            if i:
                self.assertEqual(phases.phase, "finishing")
                self.assertEqual(adm.completed, 1)
                self.assertEqual(len(gate._open), 1)
                if fault == "early-end":
                    gate.end(hold.tickets[0])
                if fault == "lost":
                    gate.disconnected(hold.tickets[0])
                if fault == "extra":
                    gate.arrive()

            def check():
                if i and bridge.ticket is not None:
                    if fault == "expired-marker":
                        return False
                    if fault == "late-end":
                        gate.end(hold.tickets[0])
                    if fault == "replaced":
                        frames[-1] = dict(frames[-1])
                return (slot.current(adm, feed.interval, feed.pending)
                        and slot.marker == tuple(frozen.entries.items()) and token in adm.live
                        and boot() < binding[1])

            def write(data):
                self.assertEqual(data, body)
                self.assertEqual(bridge.reads["0"]["tiles"], 61440)
                self.assertEqual(bridge.ticket.epoch, i + 1)
                self.assertTrue(all(f["duty"] == [0] for f in frames[1:]))
                writes.append(rid)
                return len(data) - int(i and fault == "short")

            def response():
                self.assertIn(bridge.ticket, gate._pending)
                with self.assertRaisesRegex(ValueError, "incomplete serial pair"):
                    hold.close_serial()
                if not i:
                    adm.finish(token, True)
                elif fault == "broken":
                    raise EOFError("response break")
                return clients.report(plan[0] if i and fault == "wrong-rid" else entry,
                                      phases.end + 1)

            bridge = After100(hold, *args, check)
            before = len(frames)
            try:
                interim = 0 if i and fault == "no-interim" else boot()
                hold.exchange(phases, bridge, rid, body, t100=interim, until=binding[1],
                              write=write, response=response)
            except (ValueError, RuntimeError, EOFError, TimeoutError) as error:
                if not i or not fault:
                    raise
                self.assertEqual(str(error), SERIAL_ERRORS[fault])
                if fault in ("early-end", "lost", "extra", "no-interim"):
                    self.assertEqual(len(frames), before)
                adm.finish(token, False)
                attempted = fault in ("short", "broken", "wrong-rid")
                self.assertEqual(len(writes), 1 + attempted)
                if attempted:
                    self.assertEqual(gate._open, set(hold.tickets))
                    self.assertIn(bridge.ticket, gate._uncertain)
                    self.assertIn(bridge.ticket, gate._pending)
                    with self.assertRaises(ValueError):
                        gate.end_group(hold.tickets)
                self.assertEqual((adm.completed, adm.unknown), (1, 1))
                self.assertTrue(hold.failed)
                self.assertTrue(all(f["duty"] == [0] for f in frames[1:]))
                return
            tickets[rid] = bridge.ticket
            if i:
                adm.finish(token, True)
        self.assertIsNone(fault)
        self.assertEqual(writes, list(tickets))
        self.assertEqual(phases.step(), "delivered")
        with self.assertRaisesRegex(ValueError, "delivery and idle"):
            hold.close_serial()
        self.assertEqual(gate._open, set(tickets.values()))
        self.assertEqual(phases.step("settled", True), "settled")
        return phases

    def verify(self, count, fault=None, *, overlap=True, serial=False):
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

            expected = None

            def publish(action, epoch, sample):
                if serial and action.permille and frames:
                    self.assertEqual((epoch, gate._revision), expected)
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
                nonlocal expected
                self.assertEqual(phases.step(), "settled")
                self.assertEqual(list(tickets), [e["rid"] for e in plan])
                self.assertEqual(hold.remaining, 0)
                if serial:
                    expected = hold.close_serial()
                    self.assertEqual(expected, (2, 6))
                    with self.assertRaises(ValueError):
                        hold.close_serial()
                else:
                    gate.end_group(tuple(reversed(tickets.values())))
                self.assertTrue(all(f["duty"] == [0] for f in frames[1:]))
                mark = len(frames)
                action = gate.observe(idle_telemetry, confirmed_idle=True)
                self.assertEqual(action, Decision(1000, False, "idle"))
                self.assertEqual(len(frames), mark + 1)
                self.assertEqual(frames[-1]["duty"], [1000])
                self.assertEqual(frames[-1]["epoch"], tickets[plan[-1]["rid"]].epoch)

            run = clients.Cohort80().run_group
            if serial:
                args = gate, observer, frames, outputs, generations
                phases = self.serial_pair(plan, hold, args, tickets, fault)
                if fault:
                    return
                resume(phases)
            elif fault:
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
            else:
                run(plan, overlap, confirm=confirm, on_settled=resume)
            signal(proc, b"issued\n")
            self.assertEqual(proc.wait(timeout=2), 0)
            events, snapshots = _record_bytes(path.read_bytes(), _commands(frames, 0, "0"),
                                               generation=generation)
            self.assertEqual(len(events), count+2)
            self.assertEqual(snapshots, {1: 0, **dict.fromkeys(range(3, count + 3), 61440)})

    def test_serial90(self):
        for fault in (None, *SERIAL_ERRORS):
            with self.subTest(fault=fault):
                self.verify(2, fault, serial=True)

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
