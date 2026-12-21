"""Exercise the actual candidate cut functions with in-memory clocks and requests."""
import ast
import hashlib
import json
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace
import unittest

LAB = Path(__file__).resolve().parents[1] / "isolate64"
Admission = runpy.run_path(str(LAB / "gateway_admission3.py"))["Admission"]
Barrier = runpy.run_path(str(LAB / "gateway_witness3.py"))["Barrier"]
NS = 10**9
PINS = {
    "draft2": "7b4622373e23fb74b575c20244867479d95a2fa9a884847705e7b1d86ce47e0a",
    "draft3": "0aa9455b8339d63732c6e70985d66e0c56b25670d19d36449c16bea5e344ea0c",
    "draft4": "246a556c50861295fefcb567826ce7f885a718b446d49a60bf20fab30c96b49e",
}


def extract(path):
    tree = ast.parse((path / "window.py").read_bytes())
    literal, = [n for n in tree.body if isinstance(n, ast.Assign)
                and getattr(n.targets[0], "id", None) == "SITE"]
    code = ast.literal_eval(literal.value)
    fn, = [n for n in ast.parse(code).body if getattr(n, "name", "") == "cut_and_drain"]
    text = ast.get_source_segment(code, fn)
    assert hashlib.sha256(text.encode()).hexdigest() == PINS[path.name]
    return compile(text, "<isolated drain>", "exec")


class Cut(unittest.TestCase):
    def setUp(self):
        self.events = {}
        self.samples = 0

    def run_cut(self, rev, fault=None):
        # Same shape as the operator observation. One historical disconnect
        # and a distinct request in progress in this generation.
        gate = Admission()
        tx = []
        gen = "f"*32
        t = [20*NS]
        gate.finish(gate.decide(lambda: (None, None))[0], False)
        upload, _ = gate.decide(lambda: (None, None))

        def read(pid, generation):
            pending = 0
            if gate.interval:
                self.samples += 1
                assert gate.decide(lambda: (gate.interval, 503)) == (None, 503)
                if self.samples == 2 and fault != "busy":
                    gate.finish(upload, fault != "disconnect")
                    pending = 1
                if fault == "new" and self.samples == 3:
                    gate.admitted += 1
                    gate.completed += 1
            t[0] += 1000
            data = gate.snapshot(gate.interval, pending)
            row = dict(data, at=t[0], pid=pid, generation=generation)
            return json.loads(json.dumps(row)), t[0]-1, t[0]+1

        def commit(active):
            assert active == 1
            t[0] += 1000
            self.events["entry"] = t[0]
            return t[0]

        def publish(start):
            lease = (start, start+92*NS)
            gate.observe(lease)
            scope["initial9"] = read(42, gen)
            return lease

        def delivery():
            # A brief nonempty send queue on the second observation must
            # trigger observation again, never assume that the bytes were a 503.
            tx.append(True)
            return fault != "stuck" and not (fault == "brief" and len(tx) == 2)

        def sleep(seconds):
            t[0] += round(seconds*NS)

        def record(key, value):
            assert key not in self.events
            self.events[key] = value

        state = dict(benchmark_hold=False, gpu_unknown=False, queued=[], active=[],
                     unknown=[], stop_failed=False, engine_state="ready")
        noop = lambda *_: None
        scope = dict(PROXY=42, APPGEN=gen, APPREV=0, NS=NS, read3=read, Barrier3=Barrier,
                     ac=SimpleNamespace(status=lambda: state, clients=lambda: 1),
                     time=SimpleNamespace(time=lambda: t[0]/NS, sleep=sleep),
                     now=lambda: t[0], require_active=noop, managed9=noop,
                     direct=noop, rules=noop, ncheck=noop, collector=lambda _: 1,
                     commit=commit, publish9=publish, record=record, delivery_clear9=delivery,
                     demand=lambda *_: dict(complete=True, unknown=0, clients=len(gate.live),
                                            active=0, queued=0, frozen=0, paused=0,
                                            busy=fault == "engine"),
                     clear26=noop, stock=lambda: True, generations=noop, proof3=noop)
        exec(extract(base/rev), scope)
        scope["cut_and_drain"]({}, 1, t[0])

    def test_pre_cut_deadlock(self):
        with self.assertRaises(AssertionError):
            self.run_cut("draft2")
        self.assertNotIn("entry", self.events)

    def test_closure_and_drain(self):
        self.run_cut("draft4")
        self.assertGreaterEqual(self.samples, 5)
        self.assertEqual(self.events["unknown-baseline"]["unknown"], 1)
        self.assertIn("drained", self.events)

    def test_transient_previously_aborted(self):
        with self.assertRaises(AssertionError):
            self.run_cut("draft3", "brief")
        self.assertIn("cut", self.events)
        self.assertNotIn("drained", self.events)

    def test_transient_rechecked(self):
        self.run_cut("draft4", "brief")
        self.assertIn("drained", self.events)

    def test_no_drain(self):
        for fault in ("new", "disconnect", "busy", "stuck", "engine"):
            with self.subTest(fault=fault):
                self.setUp()
                with self.assertRaises(AssertionError if fault in ("new", "disconnect") else TimeoutError):
                    self.run_cut("draft4", fault)
                self.assertIn("cut", self.events)
                self.assertNotIn("drained", self.events)
                self.assertNotIn("unknown-baseline", self.events)


if __name__ == "__main__":
    assert __debug__ and sys.flags.isolated and sys.flags.dont_write_bytecode
    base = Path(sys.argv[1])
    unittest.main(argv=[sys.argv[0]])
