# SPDX-License-Identifier: MIT
"""Open-path refusal only. Synthetic transport and files, no operator entry."""
import ast
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import re
import runpy
import tempfile
import unittest

here = Path(__file__).parent
early = runpy.run_path(str(here / "early.py"))
source = os.getenv("CLEAR247_BASE")
jobs = {"count": 1, "class": "service", "state": "running"}
origin = {"unknown": 7}
spec = {"old.py": "old", "new.py": "new"}
pin = hashlib.sha256(json.dumps(origin, sort_keys=True).encode()).hexdigest()
busy = dict(busy=True, identity=[4, 6], jobs=jobs, origin_sha256=pin)


class JobBusy(RuntimeError):
    pass


class TestEarlyDry(unittest.TestCase):
    def guest(self, exc, stale=False, unexpected=False):
        code = early["adapt_dry"]("""
_phase='first-health'
g['gatecheck'](False,probe_end=_probe_end)
_phase='before-exchange'
print(json.dumps(dict(next_phase=True)))
""")
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            for name in (*spec, "origin.json"):
                (base / name).touch()
            if unexpected:
                (base / "intent.json").touch()
            identity = [base.stat().st_dev, base.stat().st_ino]

            def gatecheck(live, probe_end):
                self.assertFalse(live)
                self.assertEqual(probe_end, 42)
                if exc:
                    raise exc

            g = dict(gatecheck=gatecheck, JobBusy241=JobBusy, ORIGIN_PIN=pin,
                     o=dict(jobs=jobs), swap=base / "absent")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                exec(code, dict(g=g, base=base, os=os, json=json, spec=spec,
                                bound_origin=lambda: "" if stale else pin,
                                identity=identity, _probe_end=42))
            result = json.loads(out.getvalue())
            if exc:
                self.assertEqual(result, dict(busy, identity=identity))
            return result

    def test_only_named_busy_becomes_refusal(self):
        self.assertTrue(self.guest(JobBusy())["busy"])
        self.assertEqual(self.guest(None), {"next_phase": True})
        for failure in (AssertionError(), TimeoutError(), RuntimeError()):
            with self.assertRaises(type(failure)):
                self.guest(failure)

    def test_no_refusal_on_changed_origin_or_unexpected_files(self):
        for bad in (dict(stale=True), dict(unexpected=True)):
            with self.assertRaises(AssertionError):
                self.guest(JobBusy(), **bad)

    def test_wrong_boundary_is_rejected(self):
        with self.assertRaises(ValueError):
            early["adapt_dry"]("g['gatecheck'](False)\n")


@unittest.skipUnless(source, "private inputs")
class TestEarlyFlow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Compile only the helpers under test from the sealed candidate.
        build = runpy.run_path(str(here / "clear247.py"))["build"]
        files, _ = build(Path(source))
        cls.load_helpers(files["controller.py"])

    @classmethod
    def load_helpers(cls, src):
        tree = ast.parse(src)
        helpers = {"flow", "check_result", "diagnose", "dry_busy241", "valid_jobs241",
                   "digest", "exchange", "read", "save", "sync", "report", "receiver",
                   "line_numbers", "discrepancy", "Unconfirmed"}
        constants = {"STEPS", "PHASES", "KINDS", "TRANSPORT", "ERRORS"}
        nodes = [n for n in tree.body if getattr(n, "name", "") in helpers or
                 isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") in constants]
        cls.ns = dict(os=os, json=json, hashlib=hashlib, NS=10**9,
                      instrument=lambda code, stage=False: code, re=re)
        exec(compile(ast.Module(body=nodes, type_ignores=[]), "<local>", "exec"), cls.ns)

    def simulate(self, dry, *, stage_ok=True, audit_changes=None, fault=None, wrong_intent=False):
        self.calls = []
        self.ready = None

        spec_items = spec.items()

        class Bundle:
            _origin = json.dumps(origin, sort_keys=True)
            spec = dict(spec_items)

            def bind(self, snap):
                pass

            def build(self, step, *args, **kwargs):
                return "_wait_jobs=False" if step == "ready" else step

        ns = self.ns
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)

            def remote(step, target, wire, timeout):
                self.calls.append(step)
                code = "" if step == "dry" and wrong_intent else wire
                ns["receiver"](base, step + ".intent", dict(sha256=ns["digest"](code.encode())))
                if step == fault:
                    raise TimeoutError
                if step == "inventory":
                    row = dict(identity_match=True, dependencies=True, no_units=True,
                               no_tables=True, paths_clear=True, origin=origin, begin=1, end=2)
                elif step == "stage":
                    row = dict(verified=stage_ok, identity=[4, 6])
                elif step == "dry":
                    row = dry
                elif step == "ready":
                    self.ready = wire
                    row = dict(step="check", allowed=False, open=True, jobs=jobs)
                elif step in ("audit", "clean"):
                    row = dict(mode=step, clean=step == "clean", identity=[4, 6],
                               hashes={**spec, "origin.json": pin}, rows=dict(origin=origin),
                               returned=dict(restarted=False, digest="old"), boot="b",
                               health=[200, 200, 401], protection=True, gone=True,
                               committed=False, cut=False, restricted=False, evidence="e",
                               resources=dict(mode="idle", proof=True))
                    if step == "audit" and audit_changes:
                        row.update(audit_changes)
                else:
                    self.fail("unexpected dispatch")
                ns["receiver"](base, step, dict(data=row))
                return row

            def request(step, code, timeout):
                return ns["exchange"](base, remote, step, code, timeout)

            return ns["flow"](Bundle(), request)

    def test_busy_retires_only_once_before_ready(self):
        result = self.simulate(busy)
        self.assertEqual(self.calls, ["inventory", "stage", "dry", "audit", "clean"])
        self.assertFalse(result["submitted"] or result["cut"] or result["committed"])
        self.assertTrue(result["restored"] and result["clean"])

    def test_ready_wait_not_duplicated(self):
        good = dict(same=True, gate=True, groups=True, paired=True,
                    health=[200, 200, 401], demand=dict(complete=True, unknown=0))
        for with_jobs in (True, False):
            self.simulate(dict(good, jobs=jobs) if with_jobs else good)
            self.assertEqual(self.ready, "_wait_jobs=" + str(not with_jobs))
            self.assertEqual(self.calls, ["inventory", "stage", "dry", "ready", "audit", "clean"])

    def test_ambiguous_refusal_never_audits(self):
        for bad in (dict(fault="dry"), dict(wrong_intent=True), dict(stage_ok=False)):
            with self.assertRaises((self.ns["Unconfirmed"], AssertionError)):
                self.simulate(busy, **bad)
            self.assertNotIn("audit", self.calls)
        for reply in (dict(busy, identity=[4, 7]), dict(busy, origin_sha256="0"*64),
                      dict(busy, jobs=dict(jobs, count=True)), dict(busy, busy=1),
                      dict(busy, extra=0), dict(busy, rc=1), dict(busy, guest_error=True),
                      dict(busy, jobs=dict(jobs, name="unit")), dict(guest_error=True)):
            with self.assertRaises((self.ns["Unconfirmed"], AssertionError)):
                self.simulate(reply)
            self.assertEqual(self.calls, ["inventory", "stage", "dry"])

    def test_audit_failure_never_cleans_and_lost_clean_is_not_replayed(self):
        for change in (dict(rows=dict(origin={})), dict(rows=dict(origin=origin, start={})),
                       dict(hashes=spec), dict(protection=False), dict(restricted=True),
                       dict(returned=dict(restarted=True, digest="old"))):
            with self.assertRaises(AssertionError):
                self.simulate(busy, audit_changes=change)
            self.assertEqual(self.calls[-1], "audit")
        for step in ("audit", "clean"):
            with self.assertRaises(self.ns["Unconfirmed"]):
                self.simulate(busy, fault=step)
            self.assertEqual(self.calls[-1], step)
            self.assertEqual(self.calls.count(step), 1)


if __name__ == "__main__":
    unittest.main()
