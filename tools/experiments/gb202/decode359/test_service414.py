# SPDX-License-Identifier: MIT
"""No site imports or I/O. Use NEURO_STOCK_SOURCE for the host patch fixture."""
import ast
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "live19"), str(HERE.parent / "isolate64")]
from service414 import Barrier, CONTENT, OTHER, PROFILE, Service, require
from test_witness3 import BASE, IDLE
from control_witness import CohortPlan, CohortWitness
from service414 import stream_report


class Checks(unittest.TestCase):
    def setUp(self):
        self.t = 250
        self.lease = 100, 4000 * 10**9
        self.calls = []
        self.free = self.hold = True
        self.delay = self.exception = False
        self.extra, self.bad = {}, {}
        drain = Barrier(42, "e"*32, BASE, 9, 12, max_lease_ns=self.lease[1])
        self.row = dict(IDLE, interval=list(self.lease))
        self.assertTrue(drain.observe(self.row, 199, 205, self.lease))
        plans = {k: dict(rid=x*32, body_sha256=x*64, prompt_tokens=371,
                         completion_tokens=192, assignment_match=True, answer_correct=True)
                 for k, x in (("Q", "a"), ("OBS", "b"))}
        self.s = Service(drain, self.read, lambda: self.free, self.probe, plans, clock=lambda: self.t)

    def done(self):
        self.row["completed"] += 1
        self.row["active"] = 0

    def read(self, pid, generation):
        self.t += 10
        result = dict(self.row, at=self.t-1), self.t-2, self.t
        if self.delay and self.calls and self.row["active"] and self.t > self.reply:
            self.done()
            self.delay = False
        return result

    def probe(self, target, cid, inv, until, entry, body):
        self.calls.append(target)
        if self.exception:
            raise TimeoutError
        rid = entry["rid"]
        self.row["admitted"] += 1
        self.row["active"] = 1
        self.reply = self.t + 25
        self.assertTrue(body(rid, self.hold))
        r = dict(entry, ok=True, digest_match=True, error_free=True, http_status=200,
                 profile_sha256=PROFILE, content_sha256=CONTENT, error=None,
                 stream_id_consistent=True, finish_reason="length", max_tokens=192,
                 body_ns=self.t+1, headers_ns=self.t+2, content_first_ns=self.t+3,
                 done_ns=self.t+4, eof_ns=self.t+5, finish_ns=self.t+6)
        self.t += 10
        r.update(self.bad)
        if not self.delay:
            self.done()
        evidence = dict.fromkeys(OTHER, True)
        evidence.update(id=cid, inv=inv)
        evidence.update(self.extra)
        return dict(rid=rid, report=r, code=0), evidence

    def accept(self, target="OBS"):
        return self.s.accept(target, target+"-cid", target+"-inv", 3500)

    def test_round_trip(self):
        self.t = 1200 * 10**9
        for target in ("OBS", "Q"):
            self.assertEqual(self.s.facts(), dict(clients_drained=True, admission_closed=True))
            self.assertIs(self.accept(target)["stream"], True)
            self.s.facts()
        self.assertEqual(self.calls, ["OBS", "Q"])

    def test_measured_cohort_then_return(self):
        self.accept()
        entry = dict(rid="c"*32, body_sha256="3"*64, prompt_tokens=371,
                     completion_tokens=192, assignment_match=True, answer_correct=True)
        witness = CohortWitness(42, "e"*32, self.lease, *self.read(42, "e"*32),
                                plan=[entry], max_lease_ns=self.lease[1])
        def advance(event, proof=None):
            return witness.observe(*self.read(42, "e"*32), event=event, proof=proof)
        advance("headers")
        with self.assertRaises(ValueError):
            self.s.after_measurement(witness)
        event, _ = self.probe("OBS", "cid", "inv", 3500, entry,
                              lambda rid, hold: advance("body", dict(rid=rid, hold=hold)) == "body")
        advance("delivered", event["report"])
        advance("settled", True)
        self.s.after_measurement(witness)
        with self.assertRaises(ValueError):
            self.s.after_measurement(witness)
        self.accept("Q")

    def test_late_registry(self):
        self.delay = True
        self.accept()
        self.assertEqual(self.calls, ["OBS"])

    def test_unknown_does_not_retry(self):
        self.exception = True
        with self.assertRaises(TimeoutError):
            self.accept()
        with self.assertRaises(ValueError):
            self.accept()
        self.assertEqual(self.calls, ["OBS"])

    def test_drain(self):
        for fault in (dict(interval=None), dict(interval=[100, 800]), dict(revision=4),
                      dict(generation="f"*32), dict(unknown=1, admitted=2), dict(pending=1),
                      dict(active=1, admitted=2), dict(admitted=2, completed=2)):
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                self.setUp()
                self.row.update(fault)
                self.s.facts()

    def test_uncovered_path(self):
        self.free = False
        with self.assertRaises(ValueError):
            self.accept()
        self.assertFalse(self.calls)

    def test_no_hold(self):
        self.hold = False
        with self.assertRaises(ValueError):
            self.accept()

    def test_deadline(self):
        self.t = 3500 * 10**9
        with self.assertRaises(ValueError):
            self.accept()
        self.assertFalse(self.calls)

    def test_reject_old_or_bad_answers_allow_drain(self):
        for change in (dict(body_ns=5), dict(rid="d"*32), dict(profile_sha256="wrong"),
                       dict(content_sha256="wrong"), dict(finish_reason="error"),
                       dict(error="lost"), dict(stream_id_consistent=False),
                       dict(body_sha256="b"), dict(finish_ns=10), dict(completion_tokens=64)):
            with self.subTest(change=change):
                self.setUp()
                self.bad = change
                with self.assertRaises(ValueError):
                    self.accept()
                self.s.facts()
                self.bad = {}
                self.accept("Q")

    def test_other_checks(self):
        for k in ("id", "inv", *OTHER):
            with self.subTest(field=k), self.assertRaises(ValueError):
                self.setUp()
                self.extra[k] = 1
                self.accept()

    def test_extra_admission_after_failed_answer(self):
        self.bad["ok"] = False
        with self.assertRaises(ValueError):
            self.accept()
        self.row.update(admitted=3, completed=3)
        with self.assertRaises(ValueError):
            self.s.facts()


@unittest.skipUnless(os.getenv("NEURO_STOCK_SOURCE"), "supply the checked switch archive")
class Host(Checks):
    @classmethod
    def setUpClass(cls):
        source = (Path(os.environ["NEURO_STOCK_SOURCE"]) / "sol-pair-20261218/pairh.py").read_bytes()
        if sha256(source).hexdigest() != "6ec8dd1a976f7483019d5c97870db1b60d2bc26c55e707913919526bcf431237":
            raise ValueError("unexpected host")
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "pairh.py"
            path.write_bytes(source)
            for patch in ("stock405.patch", "stock414.patch"):
                subprocess.run(["patch", "--batch", "--forward", "--fuzz=0", "pairh.py"], cwd=work,
                               input=(HERE / patch).read_bytes(), check=True, capture_output=True)
            data = path.read_text()
        if any(s in data for s in ("proofs.smoke", "ac.clients", "clients_drained=True",
                                   "admission_closed=True", "proofs2")):
            raise ValueError("historical binding")
        tree = ast.parse(data)
        tree.body = [n for c in tree.body if isinstance(c, ast.ClassDef) and c.name == "Real"
                     for n in c.body if isinstance(n, ast.FunctionDef) and n.name == "accept"]
        cls.code = compile(tree, "pairh.py", "exec")

    def accept(self, target="OBS"):
        pin = SimpleNamespace(cid=target+"-cid")
        gate = SimpleNamespace(pin=pin, mode="spent", owner=target+"-inv", boot="now")
        host = SimpleNamespace(target=target, service=self.s, base_boot="now",
                               store=SimpleNamespace(read=lambda: gate), now=lambda: self.t//10**9)
        def machine():
            return dict(ActiveState="active", InvocationID=gate.owner, Restart="no",
                        MainPID=2 if getattr(self, "changed", False) and self.calls else 1)
        env = dict(pins=lambda: {target: pin}, machine=machine,
                   ac=SimpleNamespace(status=lambda: dict(engine_state="ready")),
                   ca=SimpleNamespace(inspect=lambda cid: dict(Name="/server-model", State=dict(
                       Running=True, Status="running", Pid=5, OOMKilled=False))),
                   quiet=lambda *a, **k: None, logevent=lambda *a, **k: None,
                   need=lambda ok, msg: require(ok))
        exec(self.code, env)
        return env["accept"](host, 3500)

    def test_changed_process(self):
        self.changed = True
        with self.assertRaises(ValueError):
            self.accept()

    def test_deadline(self):
        self.t = 3500 * 10**9
        with self.assertRaisesRegex(RuntimeError, "readiness limit"):
            self.accept()
        self.assertFalse(self.calls)


@unittest.skipUnless(os.getenv("NEURO_CLOSED_CONTROL"), "supply closed synthetic controls")
class Closed(unittest.TestCase):
    def test_planned_answers(self):
        root = Path(os.environ["NEURO_CLOSED_CONTROL"])
        plan = CohortPlan(json.loads((root / "spent.json").read_bytes())["clients"])
        self.assertEqual(len(plan.entries), 2)
        for i, entry in enumerate(plan.entries.values(), 1):
            event = json.loads((root / f"client-{i}-exited.json").read_bytes())
            stream_report(event, entry)


if __name__ == "__main__":
    unittest.main()
