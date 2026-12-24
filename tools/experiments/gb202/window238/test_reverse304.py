# SPDX-License-Identifier: MIT
"""Verify isolated counterbalanced build and binding to the last closed pair."""
from hashlib import sha256
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import poll301, reverse304

class Reverse(unittest.TestCase):
    def test_reject_foreign_bundle_or_session(self):
        for leg, root, pin in (("A", "relative", "0"*64), ("C", "/astra-scale26-reverse304", "0"*64),
                               ("B", "/astra-scale26-reverse304", "f"*63),
                               ("B", "/astra-scale26-reverse304", "a"*64)):
            with self.assertRaises(ValueError):
                reverse304.adapt("different session", leg, root, pin)

    @unittest.skipUnless(all("WINDOW238_"+k in os.environ for k in
                             ("KIT297", "KIT304", "A48", "B59")), "private operator kit")
    def test_exact_session_generation(self):
        old, new, a, b = (Path(os.environ["WINDOW238_"+k]) for k in
                          ("KIT297", "KIT304", "A48", "B59"))
        def digest(path):
            return sha256(path.read_bytes()).hexdigest()
        self.assertEqual(digest(new / "SHA256SUMS"),
                         "d0eb91cdc094b5437522282457f5dcc1a3063698170d9de7894a54946855d6ce")
        self.assertEqual(digest(a / "retire/verify.json"), reverse304.ORIGIN)
        self.assertEqual(digest(a / "success-evidence.json"), reverse304.PROOF)
        self.assertEqual(digest(b / "release/worker25.py"), poll301.WORKER)
        for leg in ("A", "B"):
            prior = (old / leg / "session81.py").read_text()
            pin = digest(new / leg / "build81.py")
            script = reverse304.adapt(prior, leg, new, pin)
            self.assertEqual(script, (new / leg / "session81.py").read_text())
            self.assertIn("reply+'-POLL301-RESULT1'", script)
            self.assertIn("eid=event+'-REVERSE304'", script)
            self.assertIn("assert generation!=get(p/'a48/binding.json')", script)
            self.assertIn("assert verified['ok'] and verified['independent']", script)
            with self.assertRaises(ValueError):
                reverse304.adapt(prior + " ", leg, new, pin)
            if leg == "A":
                self.assertIn("('a49', 'A', None)", script)
                self.assertIn("assert last==p/'a48'", script)
                self.assertIn("prior['pair_ref']=='b59'", script)
                self.assertIn(reverse304.PROOF, script)
            else:
                self.assertIn("('b60', 'B', 'a49')", script)
                self.assertIn(poll301.WORKER, script)
                self.assertIn("aa['confirmed_exits']==2 and not aa['delivery_unknown']", script)
