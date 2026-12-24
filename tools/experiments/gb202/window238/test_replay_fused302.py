# SPDX-License-Identifier: MIT
"""Check both stages of the HOLD replay, including errors and snapshots."""
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
import unittest

if __package__:
    from . import replay_fused302 as replay
else:
    import replay_fused302 as replay


class Published(unittest.TestCase):
    def test_paired_results(self):
        path = Path(__file__).with_name("fused302-relative.jsonl")
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        self.assertEqual(len(rows), 16)
        self.assertEqual(len({(r["run"], r["epoch"], r["late"], r["fallback"]) for r in rows}), 16)
        for row in rows:
            self.assertEqual(len(row["runs_ns"]), 16)
            for pair in row["runs_ns"]:
                self.assertEqual(len(pair), 2)
                for times in pair:
                    self.assertEqual(len(times), 2)
                    self.assertTrue(all(type(t) is int and t > 0 for t in times))
            for field, value in replay.summarize(row["runs_ns"]).items():
                self.assertEqual(row[field], value)
        for fallback, expected in ((False, 52), (True, 56)):
            self.assertEqual(sum(r["wins"] for r in rows if r["fallback"] is fallback), expected)


@unittest.skipUnless(all("WINDOW238_" + key in os.environ for key in
                          ("RESEARCH298", "KIT294", "B57", "B58")), "requires local replay fixtures")
class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        paths = {k: Path(os.environ["WINDOW238_" + k]) for k in ("RESEARCH298", "KIT294", "B57", "B58")}
        cls.addClassCleanup(setattr, sys, "path", sys.path.copy())
        temp = replay.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        for name in replay.SOURCES:
            if name in sys.modules:
                raise RuntimeError("expected isolated validators")
            cls.addClassCleanup(sys.modules.pop, name, None)
        cls.pair = replay.engines(paths["RESEARCH298"], paths["KIT294"] / "B/package",
                                  paths["B57"] / "release/worker25.py", Path(temp.name))
        cls.samples = list(replay.samples(paths["B57"], paths["B58"]))

    def test_historical_cuts(self):
        self.assertEqual(len(self.samples), 8)
        for _, _, _, root, sample in self.samples:
            for fallback in (False, True):
                old, new = (replay.measure(engine, root, sample, fallback)[0] for engine in self.pair)
                self.assertEqual(old, new)
                self.assertEqual(old[0]["phases"][-1]["last_ns"], sample[-1])
                self.assertNotEqual(old[1], old[2])
                self.assertEqual(len(old[4]), int(fallback))

    def test_pinned_synthetic_cases(self):
        import fused302
        original, fused = self.pair
        with replay.TemporaryDirectory() as tmp:
            cases = fused302.differential(original, fused)
            checks = fused302.integrated_rejections(original, fused, Path(tmp))
        self.assertEqual(len(cases), 16)
        self.assertEqual(len(checks), 3)
        self.assertTrue(all(r["same"] for r in cases + checks))
        self.assertTrue(all(r["same_state"] for r in checks))
        self.assertEqual([r["fused"]["error"] for r in checks], [
            "RuntimeError: missing HOLD write bounds", "ValueError: inconsistent compute evidence", None])

    def test_failure_order_by_rank(self):
        _, _, _, root, sample = self.samples[0]
        for key in replay.cuts.RANKS:
            for record, ack, kind, message in (
                    (True, True, ValueError, "inconsistent compute evidence"),
                    (False, True, RuntimeError, "missing HOLD write bounds"),
                    (False, False, RuntimeError, "non-monotonic progress")):
                report, first, last, now = deepcopy(sample)
                if ack:
                    del report["frames"][report["phases"][-1]["frame"]]["writes"][key]
                first[key] += b"NPROG1 1 0 0\n"
                if record:
                    first[key] += b"NOTE NDRAIN2"
                for engine in self.pair:
                    with self.assertRaisesRegex(kind, message):
                        replay.measure(engine, root, (report, first, last, now), False)

    def test_prefix_rewrite_and_bad_tail(self):
        _, _, _, root, sample = self.samples[-1]
        for key in replay.cuts.RANKS:
            for engine in self.pair:
                report, first, last, now = deepcopy(sample)
                last[key] = first[key] + b"NPROG1 1 0 0\n"
                with self.assertRaisesRegex(ValueError, "non-monotonic HOLD extension"):
                    replay.measure(engine, root, (report, first, last, now), False)
                with self.assertRaisesRegex(RuntimeError, "non-monotonic progress"):
                    replay.measure(engine, root, (report, first, last, now), True)
                last[key] = b"!" + last[key][1:]
                with self.assertRaisesRegex(ValueError, "rewritten body evidence"):
                    replay.measure(engine, root, (report, first, last, now), True)
