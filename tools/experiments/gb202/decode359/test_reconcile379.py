# SPDX-License-Identifier: MIT
"""Replay only saved accounting predicates. No manager, I/O adapters or live barrier."""
import ast
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import unittest


def pinned(root, name, digest):
    source = (root / name).read_bytes()
    if sha256(source).hexdigest() != digest:
        raise ValueError("archive mismatch")
    return source


def functions(scope, raw, names):
    selected = [n for n in ast.parse(raw).body if isinstance(n, ast.FunctionDef) and n.name in names]
    if len(selected) != len(names):
        raise ValueError("missing predicate")
    exec(compile(ast.Module(selected, []), "<offline>", "exec"), scope)


@unittest.skipUnless(os.getenv("NEURO_SCALE26"), "supply closed SCALE26 archive")
class History(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(os.environ["NEURO_SCALE26"])
        scope = dict(re=re, fullmatch=re.fullmatch, LIMIT_NS=50_000_000)
        functions(scope, pinned(root, "a54/release/gateway_witness3.py",
            "9c5736d2a7e3c81cd0b60af8c38db377db22165f6e5e381d522ab834e6ab28ab"), {"check", "require"})
        phases = pinned(root, "a54/release/phases.py",
            "27d99398aab326379b923983e180fd7f0bedcd1a3d3edaf7fa9a9a08b4a75d3a")
        # Omit unrelated imports. The single constant belongs to the pinned release.
        if b"LIMIT_NS = 50_000_000" not in phases:
            raise ValueError("wrong freshness bound")
        functions(scope, phases, {"validate_open"})
        functions(scope, pinned(root, "reconcile379/join379.inc",
            "9ab6d05b34b1cdcd7b7b28b172364c4cd680bbe5e754fcbbf315ab7c72eceaaa"),
            {"decision379", "open379", "require379", "continuity379"})
        cls.scope = scope
        job = pinned(root, "a54/release/job.py",
            "d2873263344b8c41784e16b811746046cd7a902f8472c99a66b7dc7d4dd23343")
        expected, = [ast.literal_eval(n.value) for n in ast.parse(job).body
                     if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == "expected"]
        cls.floor, cls.key = expected["floor"], expected["reconciled"]
        cls.data = json.loads(pinned(root, "reconcile379/reconcile379.json",
            "418a13e757f3afdf2e0f0bda307effbbaaf9978ddeac1503f384d7fddc5db45c"))["data"]
        cls.patch = pinned(root, "reconcile379/operation.patch",
            "5a0ce0aec8c95833de3b2584e396fb3fc80dc16ec38486bd8f72df2c4f0aeecd")

    def test_strict_check_precedes_join(self):
        self.assertIn(b"+                      floor=expected['floor'],reconciled=expected['reconciled'],public=False)", self.patch)
        self.assertLess(self.patch.index(b" check_open(history)"), self.patch.index(b"=enter379(history,frozen)"))
        row = self.data["before"]
        old = self.floor
        self.assertEqual((old["unknown"], row[0]["unknown"]), (3, 4))
        validate = self.scope["validate_open"]
        args = (*row, old["pid"], old["generation"])
        with self.assertRaises(ValueError):
            validate(*args, floor=old, reconciled=self.key, public=False)
        # Public validation only checks continuity. It cannot certify delivery.
        seen = validate(*args, floor=old, reconciled=self.key, public=True)
        self.assertEqual(seen["unknown"], 4)
        self.assertEqual(old["unknown"], 3)

    def assess(self, seed, data):
        return self.scope["decision379"](seed, data["before"], data["after"],
                    data["transport"], data["engine"], data["identity_stable"])

    def test_actual_evidence_stays_blocked(self):
        proof = self.assess(self.floor, self.data)
        self.assertFalse(proof["clear_at_sample"])
        self.assertFalse(proof["checks"]["prior_continuity"])
        for check in ("engine_quiet", "no_active", "direct_clear", "public_clear"):
            self.assertFalse(proof["checks"][check])
        self.assertFalse(proof["grant"])

    def test_independent_observation_cannot_erase_history(self):
        # Hypothetical later bracket after the active request completed.
        # Use the saved observation only as a historical comparator.
        seed = self.data["after"][0]
        data = deepcopy(self.data)
        t = seed["at"]
        for k, offset in (("before", 10), ("after", 40)):
            data[k] = (dict(seed, at=t+offset, active=0, completed=seed["completed"]+1),
                       t+offset-1, t+offset+1)
        data["transport"].update(begin=t+15, end=t+20)
        data["engine"].update(begin=t+25, end=t+30, data=dict(running=0, waiting=0))
        transport = data["transport"]["data"]
        transport["public"]["established"] = 0
        self.assertFalse(self.assess(seed, data)["clear_at_sample"])
        transport["direct"].update(pairs="paired", owners=True, established=0)
        proof = self.assess(seed, data)
        self.assertTrue(proof["clear_at_sample"])
        self.assertFalse(proof["grant"])
        self.assertEqual(proof["past_delivery"], "unknown")
        self.assertEqual(proof["key"][2:], [t+40, 4])
        self.assertEqual((self.floor["unknown"], seed["unknown"]), (3, 4))
        data["after"][0].update(unknown=5, admitted=seed["admitted"]+1)
        self.assertFalse(self.assess(seed, data)["clear_at_sample"])


if __name__ == "__main__":
    unittest.main()
