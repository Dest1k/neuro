# SPDX-License-Identifier: MIT
"""Recompute the cost of each B55 fence independently of the client clock."""
import ast
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import delta291, fence288


def data(name):
    return json.loads(Path(__file__).with_name(name+"288-relative.json").read_bytes())


class Measurements(unittest.TestCase):
    def test_strict_partition_and_handoff(self):
        rows = data("fences")["fences"]
        self.assertEqual(len(rows), 2)
        for row, expected in zip(rows, [(1, 5, 335841508, 81073684, 78221899),
                                        (2, 3, 322925074, 86548780, 82363613)], strict=True):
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
        self.assertEqual(f["until_ns"]-perf["resume265_ns"]["fresh_begin"], 14227362303)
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

    @unittest.skipUnless(all("WINDOW238_"+k in os.environ for k in ("KIT288", "KIT291", "B55")),
                         "private operator kit needed for source pin checks")
    def test_exact_change(self):
        prev, kit, f = (Path(os.environ["WINDOW238_"+k]) for k in ("KIT288","KIT291","B55"))
        source = (f/"release/worker25.py").read_text()
        worker = delta291.worker(source)
        digest = sha256(worker.encode()).hexdigest()
        self.assertEqual(digest, delta291.WORKER)
        old = (prev/"B/session81.py").read_text()
        builder = sha256((kit/"B/build81.py").read_bytes()).hexdigest()
        script = delta291.adapt(old, kit, builder, digest)
        self.assertEqual(script, (kit/"B/session81.py").read_text())
        self.assertIn("('b56', 'B', None)", script)
        self.assertIn("assert last==p/'b55'", script)
        self.assertIn("reply+'-PROBE288-RESULT1'", script)
        with self.assertRaises(ValueError):
            delta291.adapt(old, kit, builder, fence288.PROBE)
        def methods(src):
            cls, = [c for c in ast.parse(src).body if isinstance(c,ast.ClassDef) and c.name == "Worker"]
            return {m.name:ast.dump(m) for m in cls.body if isinstance(m,ast.FunctionDef)}
        a, b = methods(source), methods(worker)
        self.assertEqual(set(a), set(b))
        self.assertEqual({name for name in a if a[name] != b[name]},
                         {"__init__", "pause", "still", "stop", "abort"})
        start = "            self._ready()\n            t6 = clock()"
        self.assertEqual(worker[worker.index(start):], source[source.index(start):]
                         .replace("        self.report['finished'] = True\n",
                                  "        self.report['finished'] = True\n        self.report['fast291'] = self.fast291\n")
                         .replace("empty_group=gone)\n", "empty_group=gone)\n            self.report['fast291'] = self.fast291\n"))
