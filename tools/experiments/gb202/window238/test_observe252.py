# SPDX-License-Identifier: MIT
import ast
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import bindings, observe252, observer, pair249


class Observe(unittest.TestCase):
    def setUp(self):
        scope = {}
        exec(observe252._OUTCOME, scope)
        self.outcome = scope["fallback252"]
        self.post = dict(outcome="observed", origin="pin", verifier_lost=True,
                         effect=dict(http=[200, 200, 401], gate=dict(interval=None), stock=23,
                                     stock_mode="idle", birth=3, miner=4, runtime=2))
        self.rows = {"guard-post": self.post, "released": {}, "rescue-end": {}}

    def test_loss_separate_from_success(self):
        self.assertEqual(self.outcome(self.rows, "pin", True, True), "verifier-lost-observed")
        self.assertNotIn("restored", self.rows)
        self.assertEqual(self.outcome(dict(self.rows, restored={}), "pin", True, True), "verifier")
        self.assertEqual(self.outcome({}, "pin", True, True), "unconfirmed")

    def test_effect_missing_or_inconsistent(self):
        for state in (dict(self.post, outcome="reconcile"), dict(self.post, effect=None),
                      dict(self.post, effect=dict(self.post["effect"], stock=True)),
                      dict(self.post, effect=dict(self.post["effect"], gate={})),
                      dict(self.post, effect=dict(self.post["effect"], http=[503])),
                      dict(self.post, origin="elsewhere")):
            rows = {**self.rows, "guard-post": state}
            self.assertEqual(self.outcome(rows, "pin", True, True), "verifier-lost-reconcile")
        for gone, clear in ((False, True), (True, False)):
            self.assertEqual(self.outcome(self.rows, "pin", gone, clear), "verifier-lost-reconcile")
        for key in ("rescue-end", "released"):
            rows = self.rows.copy()
            del rows[key]
            self.assertEqual(self.outcome(rows, "pin", True, True), "verifier-lost-reconcile")

    def test_stop_observation_only_after_rescue(self):
        from textwrap import indent
        script = ("done=False\nfor _ in range(1):\n"+indent(observe252._EXIT, "    ")+
                  "\nelse:\n    done=True\n")
        for keys, expected in (([], False), (["guard-post"], False), (["rescue-end"], False),
                               (["verify-failed","rescue-end"], True),
                               (["restored","rescue-end"], True), (["guard-post","rescue-end"], True)):
            env = dict(have=keys.__contains__, g={"readrec": self.rows.__getitem__})
            exec(script, env)
            self.assertEqual(not env["done"], expected)

    @unittest.skipUnless(os.getenv("WINDOW238_ARCHIVE"), "provide both sealed archives")
    def test_actual_steps_and_controller(self):
        for leg, name in (("A", "a42"), ("B", "b48")):
            root = Path(os.environ["WINDOW238_ARCHIVE"]) / name
            original = {k: (root / k).read_text() for k in bindings.REQUIRED}
            plan = pair249.schedule(leg)
            files = observer.adapt(original, plan)
            steps = observe252.steps(files["release/steps.inc"], leg)
            for check in ("0<g['bt']()-stamp<6*10**9", "'issue_end252':stamp+(g['MARK58']+16)*10**9",
                          "g['guard_unit252']+'.service'", "assert 'restored' in records",
                          "assert gone and g['clean']() and audit==approved"):
                self.assertIn(check, steps)
            with self.assertRaises(ValueError):
                observe252.steps(steps, leg)
            ctl = observe252.controller(files["controller.py"], leg)
            with self.assertRaises(ValueError):
                observe252.controller(ctl, "B" if leg == "A" else "A")
            # Exercise the new assertions on a synthetic, local BOOTTIME axis.
            fun, = [s for s in ast.parse(ctl).body if getattr(s, "name", "") == "certify"]
            body = fun.body
            i, = [k for k,s in enumerate(body) if ast.unparse(s).startswith("extra252 =")]
            j, = [k for k,s in enumerate(body) if ast.unparse(s).startswith("timing84 =")]
            block = compile(ast.Module(body[i:j], []), "<guard proof>", "exec")
            due = 1+plan.alarm_s
            end = 5+plan.total_s
            proof = dict(origin="o", due=due, checked=4, cut=5, end=end, issue_end=end+3)
            rows = {"guard-checked": proof, "guard-ready": dict(
                confirmed=3, due=due, identity=dict(boot=1, origin="o", generation="g")),
                "launch-bound": dict(issue_end252=end+3), "budget": dict(t=[0, 1])}
            env = dict(NS=1, cfg=dict(boot=1, generation252="g"), rows=rows,
                       out=dict(audit={"origin.json": "o"}, recovery252="verifier"))
            exec(block, env)
            for k, v in (("due", due+1), ("issue_end", end-1), ("checked", 5), ("origin", "old")):
                rows["guard-checked"] = dict(proof, **{k: v})
                with self.assertRaises(AssertionError):
                    exec(block, env)
            rows["guard-checked"] = proof
            env["out"]["recovery252"] = "verifier-lost-observed"
            with self.assertRaises(AssertionError):
                exec(block, env)
