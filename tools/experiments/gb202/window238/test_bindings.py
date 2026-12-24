# SPDX-License-Identifier: MIT
"""Static checks only. Archived Python and include texts are never run."""

import ast
from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import bindings, observer, timing


ARCHIVE = os.getenv("WINDOW238_ARCHIVE")
PLAN = timing.Timing(prepare_s=90, drain_s=255, switch_s=2, load_s=390, compile_s=190,
                     warmup_s=80, trial_s=20, rollback_s=460, stock_s=75, verify_s=27)
JOB, POST, STAGE = "release/job.py", "release/post.py", "release/stage.inc"
REPLY = "release/responder52.py"


def digest(text):
    return sha256(text.encode("utf-8")).hexdigest()


def literal(tree, name):
    item, = (n for n in tree.body if isinstance(n, ast.Assign)
             and getattr(n.targets[0], "id", None) == name)
    return ast.literal_eval(item.value)


class Bindings(unittest.TestCase):
    def test_exact_link(self):
        prefix = "REPLY_SHA="
        source = f"{prefix}{digest('old')!r}\n"
        other = f"OTHER={digest('old')!r}\n"
        new = "новый текст\n"
        self.assertEqual(bindings._link(source + other, prefix, "old", new),
                         f"{prefix}{digest(new)!r}\n" + other)
        for bad in (other, source * 2, "a" + source, source.rstrip() + " or True"):
            with self.assertRaises(ValueError):
                bindings._link(bad, prefix, "old", new)

    def test_only_visible_schedule(self):
        files = {JOB: f"EARLY58={PLAN.stages!r}\n",
                 "controller.py": f"PREPARATION_US = {PLAN.prepare_s * 10**6}\n"}
        visible = bindings._schedule(files)
        self.assertEqual(visible.stages, PLAN.stages)
        self.assertEqual(visible.issue_s, PLAN.issue_s)
        for bad in ("", files[JOB] * 2, "EARLY58=some_call()", "EARLY58={'drain':True}"):
            with self.assertRaises(ValueError):
                bindings._schedule(files | {JOB: bad})

    def test_incomplete_or_unknown(self):
        fake = dict.fromkeys(bindings.REQUIRED, "unknown")
        for before in (None, {}, fake | {JOB: b"bad"}, fake):
            with self.assertRaises(ValueError):
                bindings.rebind(before, fake)


@unittest.skipUnless(ARCHIVE, "provide local A42/B48 archives")
class Pinned(unittest.TestCase):
    def inputs(self, case):
        root = Path(ARCHIVE) / case
        return {key: (root / key).read_bytes().decode("utf-8") for key in bindings.REQUIRED}

    def test_final_links_and_environment(self):
        for case in ("a42", "b48"):
            before = self.inputs(case) | {"extra": "unchanged"}
            for plan in (PLAN, replace(PLAN, drain_s=86400)):
                after = timing.adapt(observer.adapt(before, plan), plan)
                snapshots = before.copy(), after.copy()
                out = bindings.rebind(before, after)
                self.assertEqual((before, after), snapshots)
                self.assertEqual({k for k in out if out[k] != after[k]}, {JOB, POST})
                job = ast.parse(out[JOB])
                self.assertEqual(literal(job, "REPLY_SHA"), digest(out[REPLY]))
                self.assertEqual(out[JOB], after[JOB].replace(digest(before[REPLY]), digest(out[REPLY])))
                self.assertEqual(out[POST], before[POST].replace(digest(before[JOB]), digest(out[JOB])))
                checks = [n for n in ast.parse(out[POST]).body if isinstance(n, ast.Assert)]
                self.assertEqual(len(checks), 1)
                self.assertEqual(checks[0].test.values[-1].comparators[0].value, digest(out[JOB]))
                stage = literal(ast.parse(out[STAGE]), "expect")
                expected = literal(job, "expected")
                self.assertEqual(stage, {k: expected[k] for k in stage})
                self.assertEqual(literal(job, "NEW"), stage["app_hash"])
                with self.assertRaises(ValueError):
                    bindings.rebind(before, out)

    def test_drift_crossed_sources_and_mixed_clocks(self):
        a = self.inputs("a42")
        b = self.inputs("b48")
        after = observer.adapt(timing.adapt(a, PLAN), PLAN)
        for name in (JOB, POST, STAGE, "controller.py"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                bindings.rebind(a | {name: b[name]}, after)
        for name in (*a, "extra"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                bindings.rebind(a, after | {name: after.get(name, "") + "\n"})
        with self.assertRaises(ValueError):
            bindings.rebind(a, observer.adapt(timing.adapt(a, PLAN), replace(PLAN, drain_s=256)))


if __name__ == "__main__":
    unittest.main()
