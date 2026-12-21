# SPDX-License-Identifier: MIT
"""Extract just the pinned PAIR10 function. Supply fake services, processes and archive."""
import ast
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import re
import sys
import threading
import time
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import overlap14
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bct_overlap import check_services_and_demand


def extract(source):
    node, = [f for f in ast.parse(source).body if getattr(f, "name", "") == "history_idle"]
    return compile(ast.Module([node], []), "isolated-history", "exec")


class Check(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not hasattr(cls, "candidate"):
            raise unittest.SkipTest("requires the operator's original PAIR10 guest source")
        cls.code = extract(cls.candidate)

    def simulate(self, bad=None, intent=True):
        barrier = threading.Barrier(2, timeout=3)
        trace = []
        def check(value, label):
            if not value:
                raise ValueError(label)
        def run(_, cmd, *args, **kw):
            trace.append(cmd)
            if cmd == "show":
                return "\n\n".join(f"Id={unit}\nActiveState=inactive\nSubState=dead\nJob=\n"
                                   "MainPID=0\nControlPID=0" for unit in args[2:])
            if cmd == "list-jobs" and intent:
                barrier.wait()
            if cmd == bad:
                return "sol-cycle1-bc55-foreign.service"
            return ""
        def workers(*args, **kw):
            trace.append("workers")
            if intent:
                barrier.wait()
            return SimpleNamespace(returncode=0 if bad == "workers" else 1)
        def archive():
            trace.append("archive")
            check(bad != "archive", "invalid archive")
            return "checked"
        def demand():
            trace.append("demand")
            check(bad != "demand", "new work")
        pins = {k: {"name": k} for k in ("closed", "refused", "archived", "expired",
                                          "success", "deferred", "refusal12")}
        ctx = dict(kit=SimpleNamespace(cleanuid=lambda: None), H_OLD="old", H_PIN=pins,
                   ac=SimpleNamespace(run=run), sp=SimpleNamespace(PIPE=-1, DEVNULL=-2, run=workers),
                   check_services_and_demand=check_services_and_demand, _bc_elapsed={},
                   need=check, re=re, time=time, ThreadPoolExecutor=ThreadPoolExecutor)
        exec(self.code, ctx)
        if intent:
            self.assertEqual(ctx["history_idle"]("fixture", "intent", demand, archive=archive), "checked")
        else:
            ctx["history_idle"]("fixture", "preview")
        return trace

    def test_overlap_with_join(self):
        rows = self.simulate()
        self.assertCountEqual(rows, ["show", "demand", "list-jobs", "list-units", "workers", "archive"])
        self.assertLess(rows.index("demand"), rows.index("workers"))
        self.assertLess(rows.index("list-units"), rows.index("archive"))

    def test_other_phases(self):
        self.assertEqual(self.simulate(intent=False), ["show", "list-jobs", "list-units", "workers"])

    def test_refusals(self):
        for fault in ("demand", "workers", "list-jobs", "list-units", "archive"):
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                self.simulate(fault)

    def test_no_second_application(self):
        with self.assertRaises(ValueError):
            overlap14.prepare(self.candidate)


if __name__ == "__main__":
    Check.candidate = overlap14.prepare(Path(sys.argv.pop(1)).read_text())
    unittest.main()
