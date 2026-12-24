# SPDX-License-Identifier: MIT
"""HOLD error precedence and equivalence on locally preserved prefixes."""
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

if __package__:
    from . import replay_lines298 as replay
else:
    import replay_lines298 as replay


@unittest.skipUnless(all("WINDOW238_" + key in os.environ for key in
                          ("RESEARCH298", "KIT294", "B57", "B58")), "requires local replay fixtures")
class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        paths = {k: Path(os.environ["WINDOW238_" + k]) for k in ("RESEARCH298", "KIT294", "B57", "B58")}
        cls.addClassCleanup(setattr, sys, "path", sys.path.copy())
        temp = replay.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        for name in replay.RESEARCH:
            if name in sys.modules:
                raise RuntimeError("expected isolated validators")
            cls.addClassCleanup(sys.modules.pop, name, None)
        cls.pair = replay.engines(paths["RESEARCH298"], paths["KIT294"] / "B/package",
                                  paths["B57"] / "release/worker25.py", Path(temp.name))
        cls.samples = []
        for name, digest in replay.REPORTS.items():
            root = paths[name] / "worker-preserved"
            data = json.loads(replay.pinned(root / "result.json", digest))
            raw = {k: replay.pinned(root / k / "output", data["output_sha256"][k]) for k in replay.RANKS}
            for row in data["probe288"]["fences"]:
                for late in (False, True):
                    cls.samples.append((root, replay.cut(data, raw, row, late)))

    def test_identical_snapshots_and_new_rows(self):
        self.assertEqual(len(self.samples), 8)
        for root, sample in self.samples:
            original, shared = (replay.measure(engine, root, *sample)[0] for engine in self.pair)
            self.assertEqual(original, shared)
            self.assertIn(sum(len(sample[2][k]) - len(sample[1][k]) for k in replay.RANKS), (37, 296))

    def test_same_line_list_used_by_both_readers(self):
        root, sample = self.samples[0]
        shared = self.pair[1]
        seen = []

        def intercept(name):
            fn = shared.scope[name]

            def read(raw, *args, **kwargs):
                lines = kwargs["shared_keepends"]
                self.assertEqual(lines, raw.splitlines(keepends=True))
                seen.append((name, lines))
                return fn(raw, *args, **kwargs)

            return read

        with patch.dict(shared.scope, {name: intercept(name) for name in ("_record_bytes", "_progress")}):
            replay.measure(shared, root, *sample)
        self.assertEqual([name for name, _ in seen], ["_record_bytes", "_progress"] * 4)
        for record, progress in zip(seen[::2], seen[1::2], strict=True):
            self.assertIs(record[1], progress[1])

    def test_error_order(self):
        root, sample = self.samples[0]
        template, first, last, now = sample
        for broken_record, broken_ack, kind, message in (
                (True, True, ValueError, "inconsistent compute evidence"),
                (False, True, RuntimeError, "missing HOLD write bounds"),
                (False, False, RuntimeError, "non-monotonic progress")):
            report = deepcopy(template)
            if broken_ack:
                del report["frames"][report["phases"][-1]["frame"]]["writes"]
            broken = first.copy()
            broken["0"] += b"NPROG1 1 0 0\n"
            if broken_record:
                broken["0"] += b"NOTE NDRAIN2"
            for engine in self.pair:
                with self.assertRaisesRegex(kind, message):
                    replay.measure(engine, root, report, broken, last, now)
