# SPDX-License-Identifier: MIT
"""Offline tests. Never call start_group, prepare, run or a transport."""
import ast
from hashlib import sha256
import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace
import unittest


_spec = importlib.util.spec_from_file_location("window238_session", Path(__file__).with_name("session.py"))
session = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(session)

NS = 10**9
SESSION = os.environ.get("WINDOW238_SESSION")
OPERATOR = os.environ.get("WINDOW238_OPERATOR")
RETIRE = os.environ.get("WINDOW238_RETIRE")


def plan(**overrides):
    values = dict(total_s=780, prepare_s=150, issue_s=930, timeout_s=805)
    return SimpleNamespace(**(values | overrides))


class Budget(unittest.TestCase):
    def test_bad_inputs(self):
        for bad in (dict(total_s=True), dict(prepare_s=150.0), dict(issue_s=929),
                    dict(total_s=0, issue_s=150), dict(prepare_s=6, issue_s=786),
                    dict(timeout_s=779), dict(timeout_s=False)):
            with self.assertRaises(ValueError):
                session._edits(plan(**bad))
        with self.assertRaises(ValueError):
            session.adapt("", "", plan())
        with self.assertRaises(ValueError):
            session.adapt_retire("", plan())

    def test_owner_decision_and_scope(self):
        root = Path(__file__).resolve().parents[4]
        for path, digest in (("AGENTS.md", session.CHARTER_SHA256),
                             ("docs/gb202-clockaccess42-20261219.md", session.SCOPE_SHA256)):
            self.assertEqual(sha256((root / path).read_bytes()).hexdigest(), digest)
        self.assertNotEqual(session.SCOPE_SHA256, session.ENTRY_SCOPE_SHA256)

    def test_full_window_plus_launch_margin(self):
        # Extract just the added clock guard, with a synthetic BOOTTIME clock.
        timing = plan()
        builder = ast.parse(session._edits(timing)[0][1])
        edits = dict(ast.literal_eval(next(n.iter for n in builder.body if isinstance(n, ast.For))))
        guard = edits[" deadline=t+300*10**9"]
        namespace = {"t": 41 * NS, "stamp": lambda: now}
        exec("if True:\n" + guard, namespace)
        self.assertEqual(namespace["deadline"], (41 + timing.issue_s) * NS)
        latest = 41 * NS + (timing.prepare_s - 16) * NS
        for now in (41 * NS, latest - 1):
            namespace["require_launch_budget238"]()
        for now in (41 * NS - 1, latest, latest + 1, namespace["deadline"]):
            with self.assertRaises(TimeoutError):
                namespace["require_launch_budget238"]()

    def test_edits_must_be_unique(self):
        for text in ("unrelated", "old and old"):
            with self.assertRaises(ValueError):
                session._once(text, "old", "new")


@unittest.skipUnless(SESSION and OPERATOR, "provide WINDOW238_SESSION and WINDOW238_OPERATOR")
class PinnedSession(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = Path(SESSION).read_bytes().decode()
        cls.operator = Path(OPERATOR).read_bytes().decode()

    def test_original_pins_and_tampering(self):
        timing = plan()
        for source, operator in ((self.source + "\n", self.operator),
                                 (self.source, self.operator + "\n")):
            with self.assertRaises(ValueError):
                session.adapt(source, operator, timing)
        generated = session.adapt(self.source, self.operator, timing)
        with self.assertRaises(ValueError):
            session.check(generated + "\n", self.operator, timing)
        with self.assertRaises(ValueError):
            session.check(generated, self.operator, plan(issue_s=931, prepare_s=151))
        with self.assertRaises(ValueError):
            session.adapt(generated, self.operator, timing)

    def test_dynamic_operator(self):
        for total in (210, 300, 1800):
            timing = plan(total_s=total, issue_s=total + 150, timeout_s=total + 25)
            generated = session.adapt(self.source, self.operator, timing)
            session.check(generated, self.operator, timing)
            launch = session._assemble_verified(generated, self.operator)
            for term in (f"deadline=t+{timing.issue_s}*10**9",
                         f"budget_s={timing.issue_s},expires_epoch=start+{timing.issue_s},"
                         "expires_boottime=deadline",
                         f"requests=2,control=True,limit_s={total}",
                         f"stamp=submitted['at']),{timing.timeout_s})",
                         "ctl['check_age'](t,stamp(),'spend')", "and reply_ok()",
                         "verified_delivery(folder)", "grant_ranks=bind['ranks']",
                         "_pair_link(folder,bind,last)", "assert not os.path.lexists(sp)"):
                self.assertEqual(launch.count(term), 1)
            self.assertEqual(launch.count("require_launch_budget238()\n ledger_hash=append_record"), 1)
            self.assertEqual(launch.count("if name=='launch':require_launch_budget238()\n  response=transport"), 1)
            self.assertEqual(generated.count(f"events['restored']<events['budget']+{total}*10**9"), 1)
            self.assertEqual(generated.count(f"0<=x<2*{total} and delta("), 1)
            self.assertEqual(generated.count(session.OPERATOR_SHA256), 1)

    def test_recovery_budget_starts_before_cut(self):
        for total, lead in ((334, 1_105_000_000), (406, 1_168_000_000)):
            timing = plan(total_s=total, issue_s=total + 150, timeout_s=total + 25)
            source = session.adapt(self.source, self.operator, timing)
            line, = (s.strip() for s in source.splitlines()
                     if s.strip().startswith("assert events['budget']"))
            check = compile(line, "<guest-budget>", "exec", optimize=0)
            deadline = total * NS - lead
            events = dict(budget=-lead, armed=-lead + 1, released=10 * NS, restored=deadline - 1)
            exec(check, {"events": events})
            for change in (dict(restored=deadline), dict(restored=total * NS - 1),
                           dict(budget=-lead + 2), dict(released=-1)):
                with self.assertRaises(AssertionError):
                    exec(check, {"events": events | change})

    def test_distinct_historical_and_active_checks(self):
        generated = session.adapt(self.source, self.operator, plan())
        original, = (line for line in self.source.splitlines() if "assert ent['charter']==" in line)
        self.assertEqual(generated.count(original), 1)
        self.assertEqual(generated.count(f"assert ent['scope']=='{session.ENTRY_SCOPE_SHA256}'"), 1)
        self.assertEqual(generated.count(f"assert sha(ch)=='{session.CHARTER_SHA256}'"
                                         f" and sha(scope)=='{session.SCOPE_SHA256}'"), 1)
        self.assertNotIn("sha(scope)==ent['scope']", generated)

    @unittest.skipUnless(RETIRE, "provide WINDOW238_RETIRE")
    def test_retirement_link_and_window(self):
        original = Path(RETIRE).read_bytes().decode()
        for bad in (0, -1, True, 300.0):
            with self.assertRaises(ValueError):
                session.adapt_retire(original, plan(total_s=bad))
        with self.assertRaises(ValueError):
            session.adapt(self.source, self.operator, plan(), retire=original + "\n")
        for total in (210, 300, 1800):
            timing = plan(total_s=total, issue_s=total + 150, timeout_s=total + 25)
            retire = session.adapt_retire(original, timing)
            digest = sha256(retire.encode()).hexdigest()
            generated = session.adapt(self.source, self.operator, timing, retire=original)
            session.check(generated, self.operator, timing, retire=original)
            self.assertNotIn(session.RETIRE_SHA256, generated)
            self.assertEqual(generated.count(f"sha(v81/'local_retire81.py')=='{digest}'"), 2)
            self.assertEqual(generated.count("runpy.run_path(str(v81/'local_retire81.py'))"), 2)
            self.assertEqual(retire.count(f'0 < restored["elapsed_ns"] < {total * NS}'), 1)
            self.assertNotIn("300_000_000_000", retire)
            with self.assertRaises(ValueError):
                session.check(generated, self.operator, timing)
            with self.assertRaises(ValueError):
                session.check(generated.replace(digest, session.RETIRE_SHA256, 1),
                              self.operator, timing, retire=original)
            with self.assertRaises(ValueError):
                session.adapt_retire(retire, timing)


if __name__ == "__main__":
    unittest.main()
