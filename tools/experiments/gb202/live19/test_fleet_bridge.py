"""One real RequestGate with deterministic NDRAIN2 transcripts. CPU only."""
from hashlib import sha256
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here), str(here.parents[2])]

import client_hold
import gpu0_bridge as bridge
from fanout import publish
from fleet_geometry import FleetGeometry
from inference_control import Decision, Policy, RequestGate

OFFSET = 10_000
TILES = FleetGeometry.select(panel_mode="compact").tiles_per_attempt


class Fleet:
    def __init__(self, count, fault=None):
        self.ranks = tuple(str(i) for i in range(count))
        self.outputs = {k: Path(k, "output") for k in self.ranks}
        self.generations = {k: f"{int(k)+1:032x}" for k in self.ranks}
        self.fault = fault
        self.frames = []
        self.raw = {}
        self.checks = 0
        self.gate = RequestGate(self.publish, Policy(), clock=lambda: 99)
        self.frame(30, 2, 1000, 0)
        self.observer = SimpleNamespace(arm=lambda: None, wait=self.wait)

    def frame(self, at, seq, duty, epoch):
        writers = {k: SimpleNamespace(send=lambda d, n=seq+int(k): n)
                   for k in self.ranks}
        ticks = iter(t for i in range(len(self.ranks)) for t in (at+i, at+i+1))
        frame = publish(self.ranks, writers, Decision(duty, False, "mock"),
                        epoch, at, at+5, ticks.__next__, lambda: None)
        self.frames.append(frame)

    def publish(self, decision, epoch, sample):
        self.frame(100, 3, decision.permille, epoch)

    def wait(self, timeout, seq, reads, *, return_when_ready):
        assert timeout > 0 and return_when_ready
        # The last rank responds first. Sequence numbers are local to each worker.
        for key in reversed(self.ranks):
            err = self.fault if key == self.ranks[-1] else None
            if err == "missing":
                continue
            gen = "f"*32 if err == "generation" else self.generations[key]
            tiles = 0 if err == "stalled" else (int(key)+1)*TILES
            line = f"NDRAIN2 {seq[key]} 106 40 42 50 108 {tiles} {gen}\n".encode()
            raw = f"NRESUME1 {seq[key]-1} 50 40 0\n".encode() + line
            self.raw[self.outputs[key]] = raw
            reads[key] = dict(read_ns=120-int(key), end_offset=len(raw),
                              line_sha256=sha256(line if err != "receipt" else b"").hexdigest())

    def check(self):
        self.checks += 1
        if self.fault == "swap":
            self.outputs[self.ranks[-1]] = Path("replacement")
        return self.fault != "revoked"

    def actor(self, **kw):
        return bridge.After100(client_hold.hold_for_body, self.gate, self.observer,
                               self.frames, self.outputs, self.generations, self.check, **kw)

    def confirm(self, actor):
        perf = iter((94, 96, 129))
        time = SimpleNamespace(perf_counter_ns=lambda: next(perf))
        with patch.object(bridge, "boot", side_effect=[OFFSET+95, OFFSET+130]), \
                patch.object(bridge, "time", time), \
                patch.object(client_hold, "perf_counter_ns", return_value=122), \
                patch.object(client_hold, "_read_output", side_effect=self.raw.__getitem__):
            return actor(OFFSET+90, OFFSET+1_000_000_000)


class FleetBridge(unittest.TestCase):
    def test_exact_fleet_and_original_expiry(self):
        for n in (1, 2, 4):
            with self.subTest(count=n):
                f = Fleet(n)
                actor = f.actor() if n == 1 else f.actor(ranks=f.ranks)
                self.assertIs(f.confirm(actor), True)
                self.assertEqual(list(actor.reads), list(reversed(f.ranks)))
                self.assertEqual([actor.reads[k]["tiles"] for k in f.ranks],
                                 [i*TILES for i in range(1, n+1)])
                self.assertEqual(f.checks, 1)
                self.assertEqual([x["duty"] for x in f.frames], [[1000]*n, [0]*n])
                f.gate.check_group([actor.ticket])
                expiry = 100 + bridge._NIF1_TTL_NS
                self.assertTrue(actor.current(expiry-1, OFFSET+expiry-1))
                self.assertFalse(actor.current(expiry, OFFSET+expiry))
                with self.assertRaisesRegex(RuntimeError, "spent"):
                    f.confirm(actor)
                self.assertEqual(len(f.frames), 2)

    def test_plan_cannot_shrink_or_reorder(self):
        f = Fleet(2)
        with self.assertRaises(ValueError):
            f.actor()  # A larger fleet must be explicit.
        for bad in ((), ("1",), ("1", "0"), ("0", "1", "2"), ["0", "1"]):
            with self.subTest(ranks=bad), self.assertRaises(ValueError):
                f.actor(ranks=bad)
        f.generations = dict(reversed(f.generations.items()))
        with self.assertRaises(ValueError):
            f.actor(ranks=f.ranks)
        f.generations = dict.fromkeys(f.ranks, "a"*32)
        with self.assertRaises(ValueError):
            f.actor(ranks=f.ranks)
        f = Fleet(1)
        with self.assertRaises(ValueError):
            f.actor(ranks=("0", "1"))
        self.assertEqual(len(f.frames), 1)

    def test_changed_binding_before_hold(self):
        f = Fleet(4)
        actor = f.actor(ranks=f.ranks)
        f.generations["3"] = "e"*32
        with self.assertRaises(ValueError):
            f.confirm(actor)
        self.assertEqual(len(f.frames), 1)
        self.assertFalse(actor.current(140, OFFSET+140))

    def test_one_bad_rank_or_operator_check_denies_body(self):
        for fault in ("missing", "generation", "receipt", "stalled", "swap", "revoked"):
            for n in (2, 4):
                with self.subTest(fault=fault, count=n):
                    f = Fleet(n, fault)
                    actor = f.actor(ranks=f.ranks)
                    with self.assertRaises((RuntimeError, ValueError, TimeoutError)):
                        f.confirm(actor)
                    self.assertFalse(actor.current(140, OFFSET+140))
                    self.assertEqual(f.frames[-1]["duty"], [0]*n)
                    self.assertTrue(f.gate._pending)
                    with self.assertRaisesRegex(RuntimeError, "spent"):
                        f.confirm(actor)

    def test_incomplete_proof_from_adapter(self):
        for fault in ("no-sequence", "no-read", "extra-read", "positive"):
            with self.subTest(fault=fault):
                f = Fleet(4)
                actor = f.actor(ranks=f.ranks)

                def changed(*args, **kw):
                    ticket, reads = client_hold.hold_for_body(*args, **kw)
                    if fault == "no-sequence":
                        del f.frames[-1]["sequences"]["3"]
                    elif fault == "no-read":
                        del reads["3"]
                    elif fault == "extra-read":
                        reads["4"] = dict(reads["3"])
                    else:
                        f.frames[-1]["duty"][3] = 1000
                    return ticket, reads

                actor.hold = changed
                with self.assertRaisesRegex(RuntimeError, "unverified HOLD"):
                    f.confirm(actor)
                self.assertFalse(actor.current(140, OFFSET+140))

    def test_lost_evidence_before_body(self):
        for change in ("path", "generation", "seq", "read", "duty"):
            with self.subTest(change=change):
                f = Fleet(4)
                actor = f.actor(ranks=f.ranks)
                self.assertTrue(f.confirm(actor))
                self.assertTrue(actor.current(140, OFFSET+140))
                if change == "path":
                    f.outputs["3"] = Path("replacement")
                elif change == "generation":
                    f.generations["3"] = "e"*32
                elif change == "seq":
                    f.frames[-1]["sequences"]["3"] += 1
                elif change == "read":
                    actor.reads["3"]["tiles"] += TILES
                else:
                    f.frames[-1]["duty"][3] = 1000
                self.assertFalse(actor.current(141, OFFSET+141))


if __name__ == "__main__":
    unittest.main()
