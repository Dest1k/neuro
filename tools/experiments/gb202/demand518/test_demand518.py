# SPDX-License-Identifier: MIT
"""Demand-aware release_hold checks against the isolated REOPEN517 fixture."""
import ast
import hashlib
import os
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

REOPEN_SOURCE = os.environ.get("NEURO_REOPEN517_SOURCE")
FIXTURE = os.environ.get("NEURO_REOPEN517_FIXTURE")
PATCH_SOURCE = os.environ.get("NEURO_DEMAND518_SOURCE")


def scenario(suite, patch_source, busy_seconds, *, deadline=120, demand=True, **options):
    case = suite["Reopen517Test"]("test_normal_yield_completes_before_opened")
    case.setUp()
    path = Path(patch_source) / "kimi" / "stock415.py"
    tree = ast.parse(path.read_text())
    stock_class = next(node for node in tree.body
                       if isinstance(node, ast.ClassDef) and node.name == "Stock")
    function = next(node for node in stock_class.body
                    if isinstance(node, ast.FunctionDef) and node.name == "release_hold")
    module = ast.fix_missing_locations(ast.Module(body=[function], type_ignores=[]))
    namespace = {}
    exec(compile(module, str(path), "exec"), namespace)
    patched = namespace["release_hold"]
    patched.__globals__.update(case.release_hold_fn.__globals__)
    case.release_hold_fn = patched

    stock = case.stock_fn
    calls, times, issued = [], [], []

    def observe(site, op):
        now = case.release_hold_fn.__globals__["clock"]() - 1000
        state = site.h.ac.status()
        state.update(active=["new"] if demand and now < busy_seconds else [], queued=[])
        state["miner_running"] = now >= busy_seconds
        times.append(now)
        return stock(site, op)

    class Log(suite["Log"]):
        def __init__(self, op, owner, on_removed):
            op["deadline"] = 1000 + deadline
            super().__init__(op, owner, on_removed)
            issued.append(self)

        def once(self, key, value):
            calls.append(key)
            super().once(key, value)

    class Observe:
        __globals__ = stock.__globals__
        __call__ = staticmethod(observe)

    case.stock_fn = Observe()
    try:
        with patch.dict(case.harness.__func__.__globals__, {"Log": Log}):
            ok, _, _ = case.harness(**options)
    except suite["Refused"] as exc:
        if str(exc) != "HOLD release unresolved":
            raise
        ok = False
    if issued:
        assert issued[0].has("removed")
    return ok, times


@unittest.skipUnless(REOPEN_SOURCE and FIXTURE and PATCH_SOURCE,
                     "requires isolated source, fixture and patch")
class Demand518Test(unittest.TestCase):
    def setUp(self):
        self.suite = runpy.run_path(FIXTURE)
        for path, expected in (
            (Path(REOPEN_SOURCE) / "stock415.py",
             "869f47318516cb9b2ca88ddef44e9acba551fe4f7c54e148e163a8b5ef3f9c0f"),
            (Path(REOPEN_SOURCE) / "access415.py",
             "66cd55d81ab1519a4ad1cc820bb2f1d1733e7522ad95b5d8a4fa8c398717fc10"),
            (Path(FIXTURE),
             "f732cbe7b0e9e993bca905ebd19a802b9bae1208003fab6e00ee14d2bdf6c456"),
        ):
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), expected)

    def test_short_demand_still_succeeds(self):
        ok, times = scenario(self.suite, PATCH_SOURCE, 5)
        self.assertTrue(ok)
        self.assertEqual(times[-2:], [5, 5])

    def test_long_demand_can_reach_stock_inside_hard_budget(self):
        ok, times = scenario(self.suite, PATCH_SOURCE, 35)
        self.assertTrue(ok)
        self.assertEqual(times[-2:], [35, 35])

    def test_demand_never_extends_past_hard_budget(self):
        ok, _ = scenario(self.suite, PATCH_SOURCE, 35, deadline=30)
        self.assertFalse(ok)

    def test_no_demand_keeps_original_thirty_second_cap(self):
        ok, times = scenario(self.suite, PATCH_SOURCE, 35, demand=False)
        self.assertFalse(ok)
        self.assertEqual(times, [i / 2 for i in range(60)])

    def test_missing_unhold_confirmation_rejected(self):
        with self.assertRaisesRegex(self.suite["Refused"], "unconfirmed miner release"):
            scenario(self.suite, PATCH_SOURCE, 5, confirmation=False)

    def test_miner_error_does_not_wait(self):
        ok, times = scenario(self.suite, PATCH_SOURCE, 35,
                             miner_error=True, normal_yield=False)
        self.assertFalse(ok)
        self.assertLessEqual(times[-1], 0.5)

    def test_foreign_hold_does_not_wait(self):
        ok, times = scenario(self.suite, PATCH_SOURCE, 35,
                             foreign_hold=True, normal_yield=False)
        self.assertFalse(ok)
        self.assertLessEqual(times[-1], 0.5)

    def test_owner_change_rejected(self):
        with self.assertRaises(self.suite["Refused"]):
            scenario(self.suite, PATCH_SOURCE, 5, owner_change=True)


if __name__ == "__main__":
    unittest.main()
