# SPDX-License-Identifier: MIT
"""Observe the launch boundary without executing the operator or the hardware path."""
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import clock306


class Observations(unittest.TestCase):
    def setUp(self):
        self.ready = dict(gate={"at": 50}, at=55)
        self.record = dict(history=[{"at": 50}, {"at": 135}], t=[1, 200],
                           clock306=[[100+i*10, 1+i*3, 102+i*10] for i in range(6)])

    def test_analysis(self):
        r = clock306.analyze(self.ready, self.record)
        self.assertEqual((r["to_first_sample_ns"], r["to_record_ns"]), (45, 145))
        self.assertEqual(r["off_cpu_ns"], dict.fromkeys(clock306.PHASES, (5, 9)))
        self.assertEqual(r["thread_ns"], dict.fromkeys(clock306.PHASES, 3))

    def test_other_readiness_or_gate(self):
        for alt in (dict(at=101), dict(gate={"at": 51}), dict(at=True)):
            with self.assertRaises(ValueError):
                clock306.analyze(self.ready | alt, self.record)
        for t in (131, 141):
            self.record["history"][-1]["at"] = t
            with self.assertRaises(ValueError):
                clock306.analyze(self.ready, self.record)

    def test_missing_clock(self):
        clock = Mock()
        clock.thread_time_ns.side_effect = OSError
        self.assertIsNone(clock306.sample306(clock))
        self.record["clock306"][1] = None
        with self.assertRaises(ValueError):
            clock306.analyze(self.ready, self.record)

    def test_unrelated_source(self):
        with self.assertRaises(ValueError):
            clock306.steps("other", "A")
        with self.assertRaises(ValueError):
            clock306.adapt("other", "B", "/astra-scale26-clock306", "1"*64)


@unittest.skipUnless(all("WINDOW238_"+name in os.environ for name in
                         ("KIT304", "KIT306", "A49", "B60")), "private operator kit")
class Bundle(unittest.TestCase):
    def setUp(self):
        self.old, self.new, self.a, self.b = (
            Path(os.environ["WINDOW238_"+name]) for name in ("KIT304", "KIT306", "A49", "B60"))

    def test_pinned_sessions(self):
        def digest(p):
            return sha256(p.read_bytes()).hexdigest()
        self.assertEqual(digest(self.new / "SHA256SUMS"),
                         "4db8e0a6af213c7e268234e1b390f349be937abac0f38278469f46b982ec2d8a")
        self.assertEqual(digest(self.b / "retire/verify.json"), clock306.ORIGIN)
        for leg in ("A", "B"):
            src = (self.old / leg / "session81.py").read_text()
            pin = digest(self.new / leg / "build81.py")
            s = clock306.adapt(src, leg, self.new, pin)
            self.assertEqual(s, (self.new / leg / "session81.py").read_text())
            self.assertIn("eid=event+'-CLOCK306'", s)
            self.assertIn("reply+'-REVERSE304-RESULT1'", s)
            self.assertIn("assert verified['ok'] and verified['independent']", s)
            for spent in ("a49", "b60"):
                self.assertIn(f"assert generation!=get(p/'{spent}/binding.json')", s)
            if leg == "A":
                self.assertIn("assert last==p/'b60'", s)
                self.assertIn("last = _interval_source304(last, cfg)", s)
                self.assertIn("('a50', 'A', None)", s)
            else:
                self.assertIn("('b61', 'B', 'a50')", s)
                self.assertIn("aa['confirmed_exits']==2 and not aa['delivery_unknown']", s)

    def test_exact_freshness_boundary(self):
        for leg, root in (("A", self.a), ("B", self.b)):
            src = clock306.steps((root / "release/steps.inc").read_text(), leg)
            # Extract just the verified launch branch. All external calls are stubs.
            snippet = src[src.index("def sample306("):src.index("elif step=='recall':")]
            for age in (6_000_000_000-1, 6_000_000_000, 8_068_307_531):
                with self.subTest(leg=leg, age=age), tempfile.TemporaryDirectory() as d:
                    self.mock_launch(Path(d), snippet, age)

    def mock_launch(self, base, script, age):
        prior = {"at": 50}
        for name in ("origin.json", "ready-bound.json"):
            (base / name).touch()
        def gate(h):
            h.append({"at": 135})
            return h[-1]
        def record(name, **kw):
            (base / (name+".json")).write_text(json.dumps(kw | {"t": [1, 200]}))
        clock = Mock()
        clock.clock_gettime_ns.side_effect = [t for i in range(6) for t in (100+10*i, 102+10*i)]
        clock.thread_time_ns.side_effect = range(1, 17, 3)
        launch = Mock()
        g = dict(ident28=lambda stat: 1, load53=Mock(), prop=lambda *a: "not-found", unit48="unit",
                 eligible55=Mock(), readrec=lambda name: {"history": [prior]}, bt=lambda: 55+age,
                 check_open=gate, clean=lambda: True, services=list, expected={"services": []},
                 rec=record, MARK58=1, launch53=launch, applyunit="mock", APPLY58=1)
        env = dict(base=base, time=clock, step="launch", load=lambda: g, spec={}, identity=1,
                   stamp=55, previous=prior, json=json, print=Mock())
        if age >= 6_000_000_000:
            with self.assertRaises(AssertionError):
                exec(script, env)
            launch.assert_not_called()
        else:
            exec(script, env)
            launch.assert_called_once_with("mock", "apply", 1)
            self.assertEqual(set(env["reply"]), {"launched", "gate", "at"})
        g["eligible55"].assert_called_with()
        self.assertEqual(g["eligible55"].call_count, 2)
        r = json.loads((base / "launch-bound.json").read_text())
        self.assertEqual(clock306.analyze({"at": 55, "gate": prior}, r)["to_record_ns"], 145)
