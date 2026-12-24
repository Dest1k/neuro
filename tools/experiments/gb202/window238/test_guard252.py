# SPDX-License-Identifier: MIT
"""In-memory checks only. No supervisor, alarm, socket, file or miner is started."""
import ast
import os
from pathlib import Path
import re
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import bindings, guard252, observer, pair249, timing

ROOT = os.getenv("CLEAR247_SCALE") or os.getenv("WINDOW238_ARCHIVE")
NS = 10**9


def inputs():
    root = Path(ROOT) / "return249"
    return dict(guard=(root / "guard249.py").read_bytes(),
                alarm=(root / "alarm.py").read_bytes(),
                budget=(root / "window_budget.py").read_bytes())


def original(leg):
    root = Path(ROOT) / {"A": "a42", "B": "b48"}[leg]
    files = {k: (root / k).read_text() for k in bindings.REQUIRED}
    plan = pair249.schedule(leg)
    after = bindings.rebind(files, observer.adapt(timing.adapt(files, plan), plan))
    raw = (root / "release/client.py").read_bytes()
    return pair249.configure_request(after, raw)["release/job.py"]


def branch():
    ns = dict(watch="rescue", verifier="verify", re=re, NS=NS)
    exec(compile(guard252._BRANCH, "<guard adapter>", "exec"), ns)
    return ns


class UnitProof(unittest.TestCase):
    def test_require_post_hook_and_verifier(self):
        ns = branch()
        show = ("Id=rescue-guard.service\nMainPID=61\nActiveState=active\nSubState=running\n"
                "ExecStopPost=cmd guardpost252 pin hash\nInvocationID=" + "a"*32 +
                "\n\nId=verify.service\nMainPID=62\nActiveState=active\nSubState=running\n"
                "InvocationID=" + "b"*32)
        ns.update(ORIGIN_PIN="pin", sha=lambda _: "hash", base=Path("."),
                  ctl=Mock(return_value=show))
        self.assertEqual(ns["units252"](), ((61, "a"*32), (62, "b"*32)))
        for key in ("guardpost252", "pin", "hash", "active", "running", "a"*32, "b"*32):
            ns["ctl"].return_value = show.replace(key, "missing")
            with self.assertRaises((AssertionError, KeyError)):
                ns["units252"]()

    def test_unknown_client_rejected_before_source_generation(self):
        with self.assertRaises(ValueError):
            guard252.adapt("", "A", guard=b"", alarm=b"", budget=b"")


@unittest.skipUnless(ROOT, "requires RETURN249 and the paired archives")
class Pinned(unittest.TestCase):
    def test_paired_jobs_preserve_primary_and_bind_before_cut(self):
        sources = inputs()
        for leg in ("A", "B"):
            job = original(leg)
            after = guard252.adapt(job, leg, **sources)

            def methods(source):
                return {n.name: ast.dump(n) for n in ast.parse(source).body
                        if isinstance(n, ast.FunctionDef)}

            before, new = methods(job), methods(after)
            for name in ("watchdog", "alarm_due58", "launch53", "finish_access",
                         "return_miner", "mutex", "reopen", "stock_state", "stock_result"):
                self.assertEqual(before[name], new[name])
            ordering = ("launch53(watch,'rescue'", "launch53(verifier,'verify'",
                        "wait_record58('verifier-ready'", "launch_guard252()", "    arm58()",
                        "checked_guard=guard_check252()", "ch=Phases.from_public(",
                        "cut=bt()", "cover252(checked_guard,lease)", "bind55(b'scheduled")
            offsets = [after.index(k) for k in ordering]
            self.assertEqual(offsets, sorted(offsets))
            self.assertEqual(after.count("rec('restored',"), 1)
            self.assertEqual(after.count("rec('rescue-start')"), 1)
            self.assertEqual(after.count("rec('unhold',origin=ORIGIN_PIN)"), 1)
            self.assertIn("else:finish_access()", after)
            self.assertIn("assert not have('rescue-start') and not have('guard-result')", after)
            self.assertIn("guard_unit252+'.service'", after)
            self.assertIn("rec('access',http=h,sample=first_sample)", after)
            self.assertNotIn("class _Archive:", after)
            for bad in (job+" ", after, original("B" if leg == "A" else "A")):
                with self.assertRaises(ValueError):
                    guard252.adapt(bad, leg, **sources)
            for name, raw in sources.items():
                with self.assertRaises(ValueError):
                    guard252.adapt(job, leg, **dict(sources, **{name: raw+b" "}))

    def setUp(self):
        # Load the new isolated helper functions only. Avoid loading libc
        # and replace every descriptor, service and status read in the tests.
        ns = self.ns = branch()
        support = guard252._support(**inputs())
        with patch("ctypes.CDLL"):
            exec(compile(support, "<guard helpers>", "exec"), ns)
        ident = dict(origin="digest", boot="fictitious", generation="1"*32,
                     operation="op", verifier_invocation="b"*32)
        self.ready = dict(identity=ident, pid=61, invocation="a"*32, timer=3,
                          watch=4, verifier=62, due=121*NS, confirmed=NS+1)
        self.rows = rows = {"budget": {}, "hold": {}, "released": {},
                            "access": dict(sample=[{"at": 5}, 4, 6], http=[200, 200, 401]),
                            "guard-ready": self.ready, "verifier-ready": {"pid": 62},
                            "launch-bound": {"issue_end252": 350*NS}}

        def rec(name, **values):
            self.assertNotIn(name, rows)
            rows[name] = values

        def unhold():
            rec("unhold")

        effect = dict(gate={"at": 10}, stock=8, birth=9, miner=17, stock_contexts=4)
        fake_os = SimpleNamespace(environ={"INVOCATION_ID": "a"*32}, close=Mock(),
                                  pidfd_open=Mock(side_effect=ProcessLookupError()))
        ns.update(os=fake_os, identity252=lambda: ident, readrec=rows.__getitem__,
                  have=rows.__contains__, rec=rec, ORIGIN_PIN="digest", ALARM58=120,
                  EARLY58={"drain": 55}, expected={"runtime": 44}, epoch58=lambda: NS,
                  bt=lambda: 2*NS + 1, eligible55=Mock(), MARK58=334, load53=Mock(),
                  finish_access=Mock(side_effect=unhold), clean=lambda: True,
                  stock252=Mock(return_value=([effect["gate"], 9, 11], effect)))

    def test_lease_fits_at_budget_but_not_at_actual_cut(self):
        ns = self.ns
        proof = (self.ready["identity"], 121*NS, 2*NS-1)
        lease = (2*NS, 336*NS)
        self.rows["launch-bound"]["issue_end252"] = 335*NS
        with self.assertRaises(AssertionError):
            ns["cover252"](proof, lease)
        self.assertNotIn("guard-checked", self.rows)
        self.rows["launch-bound"]["issue_end252"] = 336*NS
        ns["cover252"](proof, lease)
        self.assertEqual(self.rows["guard-checked"]["end"], 336*NS)

    def test_before_marker_reads_both_services_around_kernel_evidence(self):
        ns = self.ns
        identities = ((61, "a"*32), (62, "b"*32))
        changed = (identities[0], (63, "c"*32))
        fd = ("clockid: 7\nsettime flags: 01\nit_value: (119, 0)\n")
        for last in (identities, changed):
            ns["units252"] = Mock(side_effect=[identities, last])
            with patch("time.clock_gettime_ns", return_value=2*NS), \
                    patch.object(Path, "read_text", side_effect=["Pid: 62\n", fd]):
                if last == identities:
                    self.assertEqual(ns["guard_check252"]()[1:], (121*NS, 2*NS))
                else:
                    with self.assertRaises(ValueError):
                        ns["guard_check252"]()
            self.assertEqual(ns["units252"].call_count, 2)

    def test_verifier_loss_recovery_and_serial_post(self):
        ns = self.ns
        ns["recover252"]("verifier-exit")
        ns["recover252"]("post")
        ns["finish_access"].assert_called_once()
        ns["stock252"].assert_called_once()
        self.assertNotIn("restored", self.rows)
        for tag in ("guard-result", "guard-post"):
            row = self.rows[tag]
            self.assertEqual(row["outcome"], "observed")
            self.assertTrue(row["verifier_lost"])
            self.assertEqual(row["effect"]["runtime"], 44)
            self.assertEqual(row["effect"]["sample"][0], row["effect"]["gate"])

    def test_post_takes_over_only_after_release(self):
        ns = self.ns
        del self.rows["released"]
        ns["recover252"]("post")
        self.assertEqual(self.rows["guard-post"]["outcome"], "original-rescue")
        ns["finish_access"].assert_not_called()
        ns["stock252"].assert_not_called()

    def test_post_after_loss_of_both_processes(self):
        self.ns["recover252"]("post")
        self.ns["finish_access"].assert_called_once()
        self.assertEqual(self.rows["guard-post"]["outcome"], "observed")

    def test_receipt_without_effect_never_reissues(self):
        ns = self.ns
        self.rows.update(unhold={}, unheld={})
        ns["stock252"].side_effect = TimeoutError()
        ns["recover252"]("post")
        ns["finish_access"].assert_not_called()
        ns["stock252"].assert_called_once()
        self.assertTrue(self.rows["guard-post"]["verifier_lost"])
        self.assertIsNone(self.rows["guard-post"]["effect"])
        self.assertEqual(self.rows["guard-post"]["outcome"], "reconcile")

    def test_guard_dies_verifier_still_running(self):
        ns = self.ns
        ns["os"].pidfd_open.side_effect = None
        ns["os"].pidfd_open.return_value = 55
        ns["recover252"]("post")
        self.assertFalse(self.rows["guard-post"]["verifier_lost"])
        ns["finish_access"].assert_not_called()
        ns["os"].close.assert_called_with(55)

    def test_wrong_invocation_never_touches_stock(self):
        self.ready["invocation"] = "d"*32
        self.ns["recover252"]("post")
        self.ns["finish_access"].assert_not_called()
        self.assertEqual(self.rows["guard-post"]["outcome"], "reconcile")
        self.assertFalse(self.rows["guard-post"]["verifier_lost"])


if __name__ == "__main__":
    unittest.main()
