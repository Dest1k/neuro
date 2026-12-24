# SPDX-License-Identifier: MIT
"""Keep partial traces distinct from actual positive commands."""
import json
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238.cutoff268 import ARCHIVES, first_grant, project
from tools.experiments.gb202.window238.cutoff_cost import cutoff_cost


class CutoffTests(unittest.TestCase):
    def test_incomplete_prefix_and_unknown_tail(self):
        row = dict(begin=0, fresh_begin=3, engine_end=5, end=20)
        names = ("fresh_end", "ready", "check1", "extend", "check2", "send")
        for i in range(len(names)+1):
            values = dict(row, **dict(zip(names[:i], range(4, 4+i))))
            result = cutoff_cost(values.copy())
            self.assertEqual(result["last"], names[i-1] if i else "fresh_begin")
            self.assertEqual(result["steps"], (3,)+(1,)*i)
            self.assertEqual(result["unassigned"], 17-i)
            self.assertEqual(sum(result["steps"])+result["unassigned"], result["elapsed"])
        self.assertEqual(cutoff_cost(dict(begin=0, fresh_begin=0, end=0))["steps"], (0,))

    def test_bad_prefix(self):
        row = dict(begin=0, fresh_begin=5, end=9)
        for changed in (dict(ready=6), dict(send=7), dict(fresh_end=10),
                        dict(fresh_begin=True), dict(begin=-1), dict(end=1 << 63)):
            with self.assertRaises(ValueError):
                cutoff_cost(dict(row, **changed))
        with self.assertRaises(ValueError):
            cutoff_cost(dict(begin=0, end=1))

    def test_zero_command_is_not_a_resume(self):
        hold = dict(start_ns=1, end_ns=2, duty=[0]*4)
        abort = dict(start_ns=4, end_ns=5, duty=[0]*4)
        positive = dict(start_ns=6, end_ns=10, duty=[1000]*4,
                        writes={str(i):[6+i, 7+i] for i in range(4)})
        data = dict(frames=[hold,abort], fresh_begin_ns=3)
        self.assertIsNone(first_grant(data))
        with self.assertRaises(ValueError):
            first_grant(dict(data, frames=[hold, abort, positive]))
        data.update(frames=[hold,positive], fresh_end_ns=5)
        self.assertEqual(first_grant(data), dict(last_write_ns=7, after_fresh_ns=5,
                         margin_200_ns=200_000_000-7, margin_350_ns=350_000_000-9))
        positive["writes"].pop("1")
        with self.assertRaises(ValueError):
            first_grant(data)

    def test_archive_replay(self):
        rows = json.loads(Path(__file__).with_name("cutoff268.json").read_bytes())
        self.assertEqual(tuple(rows), ARCHIVES)
        self.assertEqual(len({rows[k]["worker_sha256"] for k in ARCHIVES[:-1]}), 1)
        self.assertNotEqual(rows["b50"]["worker_sha256"], rows["b51"]["worker_sha256"])
        self.assertEqual(min(rows[k]["positive"]["margin_200_ns"] for k in ARCHIVES[:4]), 4113630)
        self.assertIsNone(rows["b50"]["positive"])
        self.assertIsNone(rows["b51"]["positive"])
        self.assertEqual(rows["b51"]["margin_180_ns"], -632970)
        self.assertEqual(rows["b51"]["incomplete"]["last"], "fresh_begin")
        if os.getenv("CLEAR247_SCALE"):
            root = Path(os.environ["CLEAR247_SCALE"])
            if (root/"b51/worker-closed.json").is_file():
                replay = {k: project(root/k) for k in ARCHIVES}
                self.assertEqual(json.loads(json.dumps(replay)), rows)
