# SPDX-License-Identifier: MIT
"""Recompute the cost of each B56 fence independently of the client clock."""
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import delta291, fence288, pair294


def data(name):
    return json.loads(Path(__file__).with_name(name+"291-relative.json").read_bytes())


class IncrementalAudit(unittest.TestCase):
    def test_strict_partition_and_handoff(self):
        rows = data("fences")["fences"]
        self.assertEqual(len(rows), 2)
        for row, expected in zip(rows, [(1, 4, 270700072, 90674826, 16471060),
                                        (2, 4, 267194131, 93006544, 13852683)], strict=True):
            marks = row["marks"]
            parts = fence288.breakdown(marks, row["handoff_ns"])
            self.assertEqual(row["parts_ns"], parts)
            self.assertEqual(marks["epoch"], row["client"])
            self.assertEqual((marks["epoch"], marks["loops"], sum(parts.values()),
                              parts["pause_audit"], parts["still_audit"]), expected)
            self.assertEqual(marks["pause"][0] + sum(parts.values()), row["handoff_ns"])
        self.assertLess(rows[0]["handoff_ns"], rows[1]["marks"]["pause"][0])

    def test_same_epoch_and_cutoff(self):
        f, w = data("fences"), data("worker")
        perf = w["perf_from_first_frame"]
        self.assertEqual(f["until_ns"]-perf["last_hold_frame_ns"], w["margins_input"]["until"])
        self.assertEqual(f["until_ns"]-perf["resume265_ns"]["fresh_begin"], 13951330043)
        for row, start in zip(f["fences"], perf["request_in_ns"], strict=True):
            marks = row["marks"]["pause"]
            self.assertLessEqual(marks[5], start)
            self.assertLessEqual(start, marks[6])
            self.assertLess(row["handoff_ns"], perf["request_end_ns"])

    def test_restoration(self):
        service = data("fences")["service"]
        self.assertTrue(all(service[k] is True for k in (
            "armed_before_cut", "protections", "retired", "return_ok")))
        times = service["from_cut_boottime_ns"]
        self.assertLess(times["armed"], times["guard-ready"])
        self.assertLess(times["guard-ready"], 0)
        self.assertLess(times["drained"], times["baseline"])
        self.assertLess(times["access"], times["restored"])
        self.assertLess(times["restored"], times["guard-post"])
        self.assertEqual(service["guard_post"], "observed")
        self.assertEqual(service["drain"]["unknown_growth"], 0)
        self.assertEqual(service["verifier_http"], [200, 200, 401])
        self.assertEqual(service["access_http"], service["verifier_http"])
        self.assertEqual(service["notice_http"], [503, 401])
        self.assertEqual((service["C_ready"], service["stock_contexts"],
                          service["stock_management"], service["removed"]), ("ready", 4, "running", 61))

    def test_change_in_both_stages(self):
        old = json.loads(Path(__file__).with_name("fences288-relative.json").read_bytes())
        new = data("fences")
        self.assertEqual(new["fast291"], [[1, True], [2, True]])
        delta = []
        for a, b in zip(old["fences"], new["fences"], strict=True):
            self.assertEqual(a["client"], b["client"])
            self.assertIs(new["fast291"][b["client"] - 1][1], True)
            x, y = [fence288.breakdown(z["marks"], z["handoff_ns"]) for z in (a, b)]
            change = {k: y[k] - x[k] for k in x}
            delta.append((change["pause_audit"], change["still_audit"],
                          change["pause_audit"] + change["still_audit"], sum(change.values())))
        self.assertEqual(delta, [(9601142, -61750839, -52149697, -65141436),
                                 (6457764, -68510930, -62053166, -55730943)])

    def test_unexpected_pair(self):
        for leg, root, pin in (("A", "relative", "0"*64), ("C", "/astra-scale26-pair294", "0"*64),
                               ("B", "/astra-scale26-pair294", "f"*63),
                               ("B", "/astra-scale26-pair294", "a"*64)):
            with self.assertRaises(ValueError):
                pair294.adapt("different session", leg, root, pin)

    @unittest.skipUnless(all("WINDOW238_"+k in os.environ for k in
                             ("B56", "KIT283", "KIT291", "KIT294")), "private operator kit")
    def test_rebuild_pair_without_executing_operator(self):
        run, a, b, target = (Path(os.environ["WINDOW238_"+k])
                             for k in ("B56", "KIT283", "KIT291", "KIT294"))
        def digest(path):
            return sha256(path.read_bytes()).hexdigest()
        self.assertEqual(digest(run / "release/worker25.py"), delta291.WORKER)
        for file, pin in (("retire/verify.json", pair294.ORIGIN),
                          ("success-evidence.json", pair294.PROOF),
                          ("worker-closed.json", pair294.CLOSED)):
            self.assertEqual(digest(run / file), pin)
        self.assertEqual(digest(target / "SHA256SUMS"),
                         "f6593853a481463bd45bd2c97d8c365710ab7a76da45857b442f8b8f421ad007")
        for folder, leg in ((b, "B"), (a, "A")):
            prior = (folder / leg / "session81.py").read_text()
            builder = digest(target / leg / "build81.py")
            script = pair294.adapt(prior, leg, target, builder)
            self.assertEqual(script, (target / leg / "session81.py").read_text())
            self.assertIn("reply+'-DELTA291-RESULT1'", script)
            self.assertIn("eid=event+'-PAIR294'", script)
            self.assertIn("assert generation!=get(p/'b56/binding.json')", script)
            with self.assertRaises(ValueError):
                pair294.adapt(prior + " ", leg, target, builder)
            if leg == "B":
                self.assertIn("('b57', 'B', None)", script)
                self.assertIn(delta291.WORKER, script)
                self.assertIn("assert last==p/'b56'", script)
            else:
                self.assertIn("('a46', 'A', 'b57')", script)
                self.assertIn("aa['confirmed_exits']==2 and not aa['delivery_unknown']", script)
                self.assertIn("slot285['slot_released']", script)

    @unittest.skipUnless(all("WINDOW238_"+k in os.environ for k in ("B55", "KIT288", "B56")),
                         "private replay archive")
    def test_one_pass_full_replay(self):
        from tools.experiments.gb202.window238 import replay293
        # The replay compares phase state and captured tails, never timing.
        pair = replay293.setup()
        for reverse in (False, True):
            pair(reverse)
