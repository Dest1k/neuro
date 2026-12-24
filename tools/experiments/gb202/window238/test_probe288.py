# SPDX-License-Identifier: MIT
"""Offline accounting of both body permissions, including nested work."""
import hashlib
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import fence288, fence_cost


class Breakdown(unittest.TestCase):
    def setUp(self):
        self.row = dict(pause=[0,1,3,6,10,15,21,28,36,45], still=[55,66,78,91,105,120,136,153],
                        epoch=1, loops=2, ready_ns=3)

    def test_components(self):
        parts = fence288.breakdown(self.row, 153)
        self.assertEqual(parts, dict(lock=28, witness=32, ready=24, bridge=6, progress=4,
                                     pause_audit=8, fenced=9, between=10, still_audit=15, group=17))
        self.assertEqual(sum(parts.values()), 153)
        raw = fence_cost.split(tuple(self.row["pause"]), tuple(self.row["still"]))
        self.assertEqual(raw["audit"], 23)
        self.assertEqual(raw["other"], 54)

    def test_partial_or_mismatched_fence(self):
        for delta in [dict(loops=0), dict(epoch=False), dict(ready_ns=8), dict(ready_ns=-1),
                      dict(pause=None), dict(still=[]), dict(pause=[0]*9), dict(still=[0]*8),
                      dict(still=[55,66,78,91,105,120,136,154])]:
            with self.subTest(delta=delta), self.assertRaises(ValueError):
                fence288.breakdown(dict(self.row, **delta), 153)
        with self.assertRaises(ValueError):
            fence288.breakdown({}, 153)

    def test_order_and_range(self):
        p, s = tuple(self.row["pause"]), tuple(self.row["still"])
        for bad in (True, 1.0, -1, 2**63, 54):
            with self.assertRaises(ValueError):
                fence_cost.split(p, s[:1]+(bad,)+s[2:])
        with self.assertRaises(ValueError):
            fence_cost.split(p, (44,)+s[1:])

    @unittest.skipUnless(all("WINDOW238_"+k in os.environ for k in ("KIT285","KIT288","B54")),
                         "private sealed fixture required")
    def test_bound_session(self):
        old, kit, prior = (Path(os.environ["WINDOW238_"+k]) for k in ("KIT285","KIT288","B54"))
        src = (old/"B/session81.py").read_text()
        worker = fence288.worker((prior/"release/worker25.py").read_text())
        pin = hashlib.sha256(worker.encode()).hexdigest()
        builder = hashlib.sha256((kit/"B/build81.py").read_bytes()).hexdigest()
        script = fence288.adapt(src, kit, builder, pin)
        self.assertEqual(script, (kit/"B/session81.py").read_text())
        self.assertIn("('b55', 'B', None)", script)
        self.assertIn("assert last==p/'b54'", script)
        self.assertIn("reply+'-PAIR285-RESULT1'", script)
        for args in [(src,old,builder,pin),(src,kit,builder,fence288.WORKER),
                     (src,kit,"",pin),(src+" ",kit,builder,pin)]:
            with self.assertRaises(ValueError):
                fence288.adapt(*args)
