"""One publisher, two requests. Deterministic CPU transcripts only."""
from hashlib import sha256
from pathlib import Path
import sys
from threading import RLock
from types import SimpleNamespace
import unittest
from unittest.mock import patch

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here), str(here.parents[2])]

import gpu0_bridge as bridge
import group_hold
from inference_control import RequestGate, Policy
from test_fleet_bridge import Fleet, OFFSET, TILES


class Pair(Fleet):
    def __init__(self, count):
        super().__init__(count)
        self.at = 100
        self.gate = RequestGate(self.publish, Policy(), clock=lambda: self.at-1)
        self.hold = group_hold.GroupHold(2, ranks=self.ranks)
        self.hold._serial_phases = SimpleNamespace(phase="finishing", lock=RLock())
        self.verified = []
        self.budgets = []
        self.recheck = lambda: True

    def publish(self, decision, epoch, sample):
        self.frame(self.at, len(self.frames)+2, decision.permille, epoch)

    def ack(self, key, seq, at):
        tiles = (int(key)+1) * TILES
        gen = self.generations[key]
        return f"NDRAIN2 {seq} {at+6} 40 42 50 {at+8} {tiles} {gen}\n".encode()

    def heartbeat(self):
        self.frame(200, 4, 0, None)
        for key in self.ranks:
            self.raw[self.outputs[key]] += self.ack(key, 4+int(key), 200)
        self.at = 300

    def wait(self, timeout, seq, reads, *, return_when_ready):
        self.budgets.append(timeout)
        if self.at == 100:
            super().wait(timeout, seq, reads, return_when_ready=return_when_ready)
            return
        assert return_when_ready and timeout > 0
        self.observed = reads
        for key in reversed(self.ranks):
            line = self.ack(key, seq[key], self.at)
            path = self.outputs[key]
            self.raw[path] += line
            reads[key] = dict(read_ns=self.at+20-int(key), end_offset=len(self.raw[path]),
                              line_sha256=sha256(line).hexdigest())
        if self.fault == "missing":
            del reads[self.ranks[-1]]
        if self.fault == "late":
            reads[self.ranks[-1]]["read_ns"] = self.limit
        if self.fault == "swapped":
            reads["0"], reads["1"] = reads["1"], reads["0"]

    def confirm_next(self, *, budget=1_000_000_000):
        actor = bridge.After100(self.hold, self.gate, self.observer, self.frames,
                                self.outputs, self.generations, self.recheck, ranks=self.ranks)
        self.actor_now = actor
        at = self.at
        perf = iter((at-6, at-4, at+29))
        clock = SimpleNamespace(perf_counter_ns=lambda: next(perf))
        self.now = at+22
        until = OFFSET + at + budget
        self.limit = min(at + bridge._NIF1_TTL_NS, at-1 + budget-50_000_000)
        self.checked = []

        def read(path):
            self.checked.append(path)
            if self.fault == "cost":
                self.now = self.limit
            return self.raw[path]

        with patch.object(bridge, "boot", side_effect=[OFFSET+at-5, OFFSET+at+30]), \
                patch.object(bridge, "time", clock), \
                patch.object(group_hold, "perf_counter_ns", side_effect=lambda: self.now), \
                patch.object(group_hold, "_read_output", side_effect=read), \
                patch("client_hold.perf_counter_ns", return_value=self.now), \
                patch("client_hold._read_output", side_effect=self.raw.__getitem__):
            assert actor(OFFSET+at-10, until)
        assert actor.current(at+40, OFFSET+at+40)
        self.verified.append(actor)
        self.gate.payload(actor.ticket)


class MultiHold(unittest.TestCase):
    def start(self, n):
        f = Pair(n)
        f.confirm_next()
        f.heartbeat()
        return f

    def refuse(self, f, **kw):
        with self.assertRaises((RuntimeError, ValueError, TimeoutError)):
            f.confirm_next(**kw)
        self.assertEqual(len(f.verified), 1)
        self.assertFalse(f.actor_now.current(340, OFFSET+340))
        self.assertTrue(f.hold.failed)
        self.assertIn(f.verified[0].ticket, f.gate._open)
        with self.assertRaises(ValueError):
            f.hold.close_serial()

    def test_one_hold_per_request_one_close(self):
        for n in (1, 2, 4):
            with self.subTest(count=n):
                f = self.start(n)
                f.confirm_next()
                self.assertEqual([x["duty"] for x in f.frames], [[1000]*n] + [[0]*n]*3)
                self.assertEqual([x["epoch"] for x in f.frames], [0, 1, None, 2])
                self.assertEqual(len(f.budgets), 2)
                self.assertEqual([a.ticket.epoch for a in f.verified], [1, 2])
                for key in f.ranks:
                    with self.subTest(rank=key):
                        a, b = [v.reads[key] for v in f.verified]
                        self.assertEqual(a["tiles"], (int(key)+1) * TILES)
                        self.assertEqual((a["tiles"], a["done_ns"]), (b["tiles"], b["done_ns"]))
                        self.assertLess(a["ack_ns"], b["ack_ns"])
                        self.assertNotEqual(a["line_sha256"], b["line_sha256"])
                with self.assertRaises(ValueError):
                    f.hold.close_serial()
                f.hold._serial_phases.phase = "settled"
                self.assertEqual(f.hold.close_serial(), (2, 6))
                self.assertEqual(len(f.frames), 4)
                self.assertFalse(f.gate._open)

    def test_each_rank_must_remain_zero(self):
        for rank in range(4):
            with self.subTest(rank=rank):
                f = self.start(4)
                f.frames[-1]["duty"][rank] = 1000
                self.refuse(f)

    def test_heartbeat_gap_invalidates_new_ack(self):
        for n in (1, 2, 4):
            with self.subTest(count=n):
                f = self.start(n)
                f.at = f.frames[-1]["start_ns"] + bridge._NIF1_TTL_NS
                self.refuse(f)

    def test_explicit_rank_plan_and_continuity(self):
        f = self.start(4)
        for ranks in ((), ("1",), ("0", "1", "2"), ("1", "0")):
            with self.subTest(ranks=ranks), self.assertRaises(ValueError):
                group_hold.GroupHold(2, ranks=ranks)
        # Replacing output paths or a generation for just one actor cannot
        # make the second request a new, smaller group.
        f.ranks = ("0", "1")
        f.outputs = {k: f.outputs[k] for k in f.ranks}
        f.generations = {k: f.generations[k] for k in f.ranks}
        self.refuse(f)
        self.assertEqual(len(f.frames), 3)

    def test_proof_cannot_be_substituted(self):
        for fault in ("missing", "swapped", "path", "generation", "first", "work", "lost", "receipt"):
            with self.subTest(fault=fault):
                f = self.start(4)
                path = f.outputs["3"]
                f.fault = fault
                if fault == "path":
                    f.outputs["3"] = Path("replacement")
                elif fault == "generation":
                    f.generations["3"] = "e"*32
                elif fault == "first":
                    f.raw[path] = f.raw[path].replace(b"106 40", b"107 40")
                elif fault == "work":
                    f.raw[path] = f.raw[path].replace(b"208 245760", b"208 307200")
                elif fault == "lost":
                    f.raw[path] = f.raw[path].split(b"NDRAIN2 7 ")[0]
                elif fault == "receipt":
                    def mutate():
                        f.observed["3"]["tiles"] += TILES
                        return True
                    f.recheck = mutate
                self.refuse(f)

    def test_single_wait_and_absolute_deadline(self):
        for budget in (51_000_000, 1_000_000_000):
            for fault in ("late", "cost", "check"):
                with self.subTest(budget=budget, fault=fault):
                    f = self.start(4)
                    f.fault = fault
                    if fault == "check":
                        def expire():
                            f.now = f.limit
                            return True
                        f.recheck = expire
                    self.refuse(f, budget=budget)
                    self.assertEqual(len(f.budgets), 2)
                    self.assertAlmostEqual(f.budgets[1], (f.limit-322)/1e9, places=12)
                    if fault == "cost":
                        self.assertEqual(f.checked, [f.outputs["0"]])


if __name__ == "__main__":
    unittest.main()
