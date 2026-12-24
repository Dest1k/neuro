# SPDX-License-Identifier: MIT
"""Counterbalanced comparison, isolated replay of B57 fences and session generation."""
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import delta291, fence288, reverse297


def load(name):
    return json.loads(Path(__file__).with_name(name + "294-relative.json").read_bytes())


class Reverse(unittest.TestCase):
    def test_instrumented_intervals(self):
        meta = load("fences")
        perf = load("worker")["perf_from_first_frame"]
        self.assertEqual(meta["fast291"], [[1, True], [2, True]])
        self.assertEqual(meta["until_ns"] - perf["resume265_ns"]["fresh_begin"], 14195106231)
        self.assertEqual(meta["until_ns"] - perf["last_hold_frame_ns"], load("worker")["margins_input"]["until"])
        values = [(92171866, 13473964, 245102493), (86283393, 12633204, 242794901)]
        previous = 0
        for n, (row, signal, expected) in enumerate(
                zip(meta["fences"], perf["request_in_ns"], values, strict=True), 1):
            marks = row["marks"]
            self.assertIs(meta["fast291"][n-1][1], True)
            self.assertEqual((row["client"], marks["epoch"], marks["loops"]), (n, n, 3))
            self.assertLess(previous, marks["pause"][0])
            self.assertTrue(marks["pause"][5] <= signal <= marks["pause"][6])
            parts = fence288.breakdown(marks, row["handoff_ns"])
            self.assertEqual(row["parts_ns"], parts)
            self.assertEqual((parts["pause_audit"], parts["still_audit"], sum(parts.values())), expected)
            previous = row["handoff_ns"]
            self.assertLess(previous, perf["request_end_ns"])
        service = meta["service"]
        leg = load("interval")["B57"]
        for key, value in leg["from_cut_ns"].items():
            self.assertEqual(service["from_cut_boottime_ns"][key], value)
        for key in ("drain", "stock_contexts", "access_http", "protections", "return_ok", "removed"):
            self.assertEqual(service[key], leg[key])

    def test_reject_foreign_bundle_or_session(self):
        for leg, root, pin in (("A", "relative", "0"*64), ("C", "/astra-scale26-reverse297", "0"*64),
                               ("B", "/astra-scale26-reverse297", "f"*63),
                               ("B", "/astra-scale26-reverse297", "a"*64)):
            with self.assertRaises(ValueError):
                reverse297.adapt("different session", leg, root, pin)

    @unittest.skipUnless(all("WINDOW238_"+k in os.environ for k in
                             ("KIT285", "KIT297", "A46", "B57")), "private operator kit")
    def test_exact_session_generation(self):
        old, new, a, b = (Path(os.environ["WINDOW238_"+k]) for k in
                          ("KIT285", "KIT297", "A46", "B57"))
        def digest(path):
            return sha256(path.read_bytes()).hexdigest()
        self.assertEqual(digest(new / "SHA256SUMS"),
                         "257591824b2b6ca1fffcb1222f7501ef6f883b18376475e050a4dda967f5db1d")
        self.assertEqual(digest(a / "retire/verify.json"), reverse297.ORIGIN)
        self.assertEqual(digest(a / "success-evidence.json"), reverse297.PROOF)
        self.assertEqual(digest(b / "release/worker25.py"), delta291.WORKER)
        for leg in ("A", "B"):
            prior = (old / leg / "session81.py").read_text()
            pin = digest(new / leg / "build81.py")
            script = reverse297.adapt(prior, leg, new, pin)
            self.assertEqual(script, (new / leg / "session81.py").read_text())
            self.assertIn("reply+'-PAIR294-RESULT1'", script)
            self.assertIn("eid=event+'-REVERSE297'", script)
            self.assertIn("assert generation!=get(p/'a46/binding.json')", script)
            self.assertIn("assert verified['ok'] and verified['independent']", script)
            with self.assertRaises(ValueError):
                reverse297.adapt(prior + " ", leg, new, pin)
            if leg == "A":
                self.assertIn("('a47', 'A', None)", script)
                self.assertIn("assert last==p/'a46'", script)
                self.assertIn("prior['pair_ref']=='b57'", script)
                self.assertIn(reverse297.PROOF, script)
            else:
                self.assertIn("('b58', 'B', 'a47')", script)
                self.assertIn(delta291.WORKER, script)
                self.assertIn("aa['confirmed_exits']==2 and not aa['delivery_unknown']", script)
