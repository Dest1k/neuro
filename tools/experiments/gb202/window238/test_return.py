# SPDX-License-Identifier: MIT
"""Replay recorded observations only. Never invoke a service manager."""
import json
from pathlib import Path
import unittest


class Rehearsal(unittest.TestCase):
    def test_isolated_guest_recovery(self):
        rows = json.loads((Path(__file__).parent / "return_lab/relative.json").read_bytes())
        causes = dict(crash="post", disconnect="loss", expire="alarm", extend="return",
                      finish="return", lossnew="loss", lostack="loss", mismatch="invalid",
                      silence="silence", unknown="loss")
        self.assertEqual(len(rows), len(causes))
        self.assertEqual({r["mode"]: r["cause"] for r in rows}, causes)
        for r in rows:
            mode = r["mode"]
            with self.subTest(mode=mode):
                self.assertEqual(r["prepared"], mode in
                                 ("extend", "lossnew", "lostack", "mismatch", "unknown"))
                self.assertLessEqual(r["recovery_ns"], r["ready_ns"])
                self.assertLessEqual(r["ready_ns"], r["opened_ns"])
                self.assertLess(r["opened_ns"], (2 if mode == "expire" else 600) * 10**9)
                self.assertEqual(r["prior_ns"], 200_000_000 if mode == "expire" else 500 * 10**9)
                self.assertEqual(r["recovery_ns"] >= r["prior_ns"], mode == "expire")
                if mode == "extend":
                    self.assertEqual((r["revision"], r["due_ns"]), (1, 1020 * 10**9))
                elif mode == "crash":
                    self.assertEqual((r["revision"], r["due_ns"]), (-1, None))
                else:
                    self.assertEqual((r["revision"], r["due_ns"]), (0, r["prior_ns"]))
