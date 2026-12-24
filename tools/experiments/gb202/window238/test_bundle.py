# SPDX-License-Identifier: MIT
"""Rehearse both snapshots from local immutable sources. No operator actions."""
import ast
from hashlib import sha256
import os
from pathlib import Path
import re
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import bindings, bundle, gateway, timing

LONG = timing.Timing(prepare_s=150, drain_s=60, switch_s=30, load_s=390, compile_s=240,
                     warmup_s=80, trial_s=20, rollback_s=470, stock_s=75, verify_s=27)
KEYS = ("ARCHIVE", "SESSION", "OPERATOR", "RETIRE", "GATEWAY_SOURCE")
SOURCES = {k: os.getenv("WINDOW238_" + k) for k in KEYS}


class Synthetic(unittest.TestCase):
    def test_missing_source(self):
        with self.assertRaises(ValueError):
            bundle.build(LONG, {}, session_source="", operator_source="",
                         retire_source="", gateway_bytes=b"")


@unittest.skipUnless(all(SOURCES.values()), "provide pinned operator and gateway snapshots")
class Bundle(unittest.TestCase):
    def test_long_notice_and_hash_chain(self):
        for case in ("a42", "b48"):
            root = Path(SOURCES["ARCHIVE"]) / case
            before = {k: (root / k).read_bytes().decode() for k in bindings.REQUIRED}
            out, candidate = bundle.build(
                LONG, before, session_source=Path(SOURCES["SESSION"]).read_text(),
                operator_source=Path(SOURCES["OPERATOR"]).read_text(),
                retire_source=Path(SOURCES["RETIRE"]).read_text(),
                gateway_bytes=Path(SOURCES["GATEWAY_SOURCE"]).read_bytes())
            self.assertEqual(sha256(candidate).hexdigest(), gateway.RESULT_SHA256)
            for name in out:
                compile(out[name], name, "exec", dont_inherit=True)
            for name, consumer in (("release/responder52.py", "release/job.py"),
                                   ("release/job.py", "release/post.py"),
                                   ("local_retire81.py", "session81.py")):
                self.assertIn(sha256(out[name].encode()).hexdigest(), out[consumer])
            # Inspect the generated predicate, without executing the guest.
            job = out["release/job.py"]
            asserts = [n for n in ast.walk(ast.parse(job)) if isinstance(n, ast.Assert)
                       and "re.fullmatch" in ast.unparse(n.test) and "delay" in ast.unparse(n.test)]
            check, = asserts
            self.assertIn("len(delay) <= len(str(MARK58))", ast.unparse(check.test))
            pattern, = [n.args[0].value for n in ast.walk(check)
                        if isinstance(n, ast.Call) and ast.unparse(n.func) == "re.fullmatch"]
            self.assertGreater(LONG.lease_s, 1000)
            for value in ("1000", str(LONG.lease_s)):
                self.assertIsNotNone(re.fullmatch(pattern, value))
            for bad in ("0", "0123", "-5", "1.5", "١"):
                self.assertIsNone(re.fullmatch(pattern, bad))
            self.assertIn("int(delay)<=upper<=MARK58", job)
            self.assertIn("0<cut-dispatched238<10*NS", job)
            self.assertIn("p.poll(min(2147483647,", job)
            self.assertEqual(out["release/stage.inc"], before["release/stage.inc"])
            self.assertNotIn(gateway.RESULT_SHA256, job)
