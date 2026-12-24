# SPDX-License-Identifier: MIT
"""Replay prior expiry and launch timing without transport or operator entry."""
import ast
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import entry310, entry308, test_clock306
from tools.experiments.gb202.window238.test_interval304 import digest, read


def private(name):
    return Path(os.environ["WINDOW238_" + name])


def value(leg, name):
    tree = ast.parse((private("KIT310") / leg / "build81.py").read_text())
    result, = (ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
               and getattr(node.targets[0], "id", None) == name)
    return result


class CheckEntry(unittest.TestCase):
    def test_a51_relative_clocks(self):
        data = read(Path(__file__).with_name("a51-entry310-relative.json"))
        measured = entry308.analyze(data["ready"], data["record"])
        self.assertEqual(measured["to_entry_ns"], 8_317_097_084)
        self.assertGreater(measured["to_entry_ns"], 6_000_000_000)
        self.assertEqual(measured["entry_to_load_ns"], 53_898_260)
        self.assertEqual(measured["thread_ns"]["entry_to_load"], 53_867_695)
        self.assertEqual(measured["to_record_ns"], 9_001_863_553)
        self.assertEqual(data["sender_elapsed_ns"], dict(
            ready=7_815_559_372, between_calls=19_409_477, launch=8_297_235_175))

    def test_no_implicit_fallback(self):
        env = dict(get=lambda _: {"no_window": True}, sha=lambda _: "0"*64)
        exec(entry310.selector(), env)
        for key in ("b60", "b61", "b62"):
            with self.assertRaises(ValueError):
                env["_interval_source310"](Path(key), {})
        with self.assertRaises(ValueError):
            entry310.adapt("unrelated", "A", "/astra-scale26-entry310", "1"*64)

    @unittest.skipUnless(all("WINDOW238_"+k in os.environ for k in ("KIT306", "KIT310")),
                         "private sources")
    def test_exact_session(self):
        new = private("KIT310")
        self.assertEqual(digest(new / "SHA256SUMS"),
                         "54ec879848657eb1b1f79c7b8ab490cd27b0ebdf8d9ad8440963926bc058b6d2")
        for leg in ("A", "B"):
            source = (private("KIT306") / leg / "session81.py").read_text()
            s = entry310.adapt(source, leg, new, digest(new / leg / "build81.py"))
            self.assertEqual(s, (new / leg / "session81.py").read_text())
            self.assertIn("eid=event+'-ENTRY310'", s)
            self.assertIn("reply+'-CLOCK306-RESULT1'", s)
            self.assertIn("known('CLOCK306-RESULT1',event)", s)
            self.assertIn("('a51', 'A', None)" if leg == "A" else "('b62', 'B', 'a51')", s)
            for spent in ("a49", "b60", "a50", "b61"):
                self.assertIn(f"assert generation!=get(p/'{spent}/binding.json')", s)
            with self.assertRaises(ValueError):
                entry310.adapt(s, leg, new, digest(new / leg / "build81.py"))

    @unittest.skipUnless("WINDOW238_KIT310" in os.environ, "private sources")
    def test_marker_does_not_renew_ready(self):
        for leg in ("A", "B"):
            files = value(leg, "FILES259")
            self.assertIn(f"if step=='launch':raw={entry308.ENTRY!r}+raw", files["controller.py"])
            s = files["release/steps.inc"]
            snippet = "entry308=[70,0,71]\n" + s[s.index("def sample306("):s.index("elif step=='recall':")]
            for age in (5_999_999_999, 6_000_000_000, 8_471_782_484):
                with self.subTest(leg=leg, age=age), tempfile.TemporaryDirectory() as d:
                    test_clock306.Bundle.mock_launch(self, Path(d), snippet, age)
                    r = read(Path(d) / "launch-bound.json")
                    out = entry308.analyze(dict(at=55, gate={"at": 50}), r)
                    self.assertEqual((out["to_entry_ns"], out["entry_to_load_ns"]), (15, 30))

    @unittest.skipUnless(all("WINDOW238_"+k in os.environ for k in ("KIT310", "B61")),
                         "private evidence")
    def test_calendar_from_real_session(self):
        # Compile only archive readers and clock predicates. No calls to the operator.
        last = Path(os.environ["WINDOW238_B61"])
        source = (Path(os.environ["WINDOW238_KIT310"]) / "A/session81.py").read_text()
        parsed = ast.parse(source)
        names = {"_pair_read", "_interval_source310", "_expiry281", "_remaining281",
                 "_prior281", "_calendar281"}
        nodes = [f for f in parsed.body if isinstance(f, ast.FunctionDef) and f.name in names]
        self.assertEqual(len(nodes), len(names))
        bind = read(last / "binding.json")
        control = last.parent / "a50"

        def confirm(manifest):
            self.assertEqual(manifest, control / "preserved.sha256")
            for line in manifest.read_text().splitlines():
                expected, name = line.split("  ")
                path = manifest.parent / name
                self.assertEqual(path.resolve().parent, control / "preserved")
                self.assertEqual(digest(path), expected)

        env = dict(get=read, sha=digest, confirm=confirm, msgHash=bind["authority"],
                   event=bind["event"], ledger=last.parents[3] / "ledger.jsonl")
        exec(compile(ast.Module(nodes, []), "<offline clock>", "exec"), env)
        cfg = value("A", "ORIGIN259")
        expiry = env["_prior281"](last, cfg)
        final = read(last / "retire/verify.json")["data"]["final"]
        self.assertEqual(cfg["last_seen"], dict(final, generation=cfg["APPGEN"], pid=cfg["PROXY"], interval=None))
        self.assertEqual(expiry, read(last / "no-window.json")["previous_expiry"])
        begin = max(expiry, cfg["last_seen"]["at"])
        sample = dict(boot=cfg["boot"], instance=cfg["instance"], begin=begin, end=begin+2)
        env["_calendar281"](last, cfg, sample)
        for alt in (dict(boot="other"), dict(instance="other"), dict(begin=expiry-1, end=expiry+1)):
            with self.assertRaises(ValueError):
                env["_calendar281"](last, cfg, sample | alt)
        for name in ("closed.json", "no-window.json", "issued.json", "binding.json",
                     "../a50/closed.json", "../a50/success-evidence.json",
                     "../a50/retire/verify.json", "../a50/preserved/baseline.json"):
            bad = (last / name).resolve()
            env["sha"] = lambda path: "0"*64 if path.resolve() == bad else digest(path)
            with self.assertRaises(ValueError):
                env["_prior281"](last, cfg)
