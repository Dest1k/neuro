# SPDX-License-Identifier: MIT
"""Exercise synthetic guards and parse optional closed source texts offline."""

import json
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.upgrade241 import bind
from tools.experiments.gb202.window238 import gateway


SOURCE = os.getenv("UPGRADE241_SOURCE")
SCALE = os.getenv("UPGRADE241_SCALE") or os.getenv("WINDOW238_ARCHIVE")


class Synthetic(unittest.TestCase):
    def test_baseline_guard(self):
        # Only the newly generated comparisons are run, on synthetic rows.
        last = dict(revision=101, unknown=3, at=900, admitted=20, completed=14, refused=50)
        code = bind._origin("eq19('revision',88,row['revision'])\n", "", last)

        def eq19(field, expected, actual, ok=None):
            if not (expected == actual if ok is None else ok):
                raise ValueError(field)

        def check(**changes):
            row = last | dict(at=901) | changes
            exec(code, {"row": row, "eq19": eq19, "__builtins__": {}})

        check()
        check(admitted=23, completed=18, refused=55)
        for field in last:
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, field):
                check(**{field: last[field] - 1})
        for changes in (dict(unknown=4), dict(unknown=0), dict(revision=102), dict(at=900)):
            with self.assertRaises(ValueError):
                check(**changes)

    def test_reject_ambiguous_edits(self):
        anchor = "original=100"
        for source in ("", "x" + anchor + "\n", (anchor + "\n") * 2, anchor + " or True\n"):
            with self.assertRaises(ValueError):
                bind._line(source, anchor, "original=200")
        for source in ("", "a=1\na=2", "a=compute()"):
            with self.assertRaises(ValueError):
                bind._literals(source, "a")

    def test_unverified_inputs(self):
        for files in (None, {}, {"release/job.py": b"data"}):
            with self.assertRaises(ValueError):
                bind.adapt(files, "", {})
        with self.assertRaises(ValueError):
            bind._snapshot("expect={}\n", {"data": {}})


@unittest.skipUnless(SOURCE and SCALE, "provide UPGRADE241_SOURCE and UPGRADE241_SCALE")
class Pinned(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(SOURCE)
        scope = Path(SCALE) / "scope238"
        cls.postcheck = (scope / "postcheck.inc").read_bytes().decode()
        cls.status = json.loads((scope / "postcheck.json").read_bytes())
        cls.files = {}
        for line in (root / "release.sha256").read_text().splitlines():
            pin, key = line.split()
            source = (root / key).read_bytes().decode()
            if bind._digest(source) != pin:
                raise ValueError("unexpected archive")
            cls.files[key] = source
        cls.files[bind._OLD] = cls.files[bind._NEW]
        cls.files[bind._NEW] = gateway.transform(cls.files[bind._OLD].encode()).decode()

    def test_shared_environment(self):
        b48 = (Path(SCALE) / "b48/release/job.py").read_bytes().decode()
        self.assertEqual(bind._digest(b48),
                         "6f0e2f8777db978b0100482d7cb852ebfc3be0231e2e2cbfc366771c71a5c93f")
        for prefix in bind._ENV:
            def proof(source):
                line, = [s for s in source.splitlines() if s.startswith(prefix)]
                return bind._digest(line)
            self.assertEqual(proof(b48), proof(self.files[bind._JOB]))

    def test_release(self):
        original = self.files.copy()
        out = bind.adapt(self.files, self.postcheck, self.status)
        self.assertTrue(original == self.files)
        self.assertEqual({k for k in out if out[k] != original[k]},
                         {bind._CONTROL, bind._JOB, bind._INVENTORY, bind._STAGE})
        fields = bind._literals(self.postcheck, "expect", "expected", "RANKS19", "BIRTHS19")
        inv, site = fields["expect"], fields["expected"]
        self.assertTrue(bind._literals(out[bind._INVENTORY], "expect")["expect"] == inv)
        preserved = ("ORIG", "NEW", "REPLY_SHA", "ORIGINAL_VIP", "unit", "side", "watch")
        self.assertTrue(bind._literals(original[bind._JOB], *preserved) ==
                        bind._literals(out[bind._JOB], *preserved))
        job = bind._literals(out[bind._JOB], "expected", "ORIGINAL_GENERATION19",
                             "RANKS19", "BIRTHS19")
        self.assertTrue(job["expected"] == {k: site[k] for k in
                                           ("boot", "group_end", "protection", "services")})
        self.assertTrue(job["ORIGINAL_GENERATION19"] == inv["APPGEN"])
        self.assertTrue(all(job[k] == fields[k] for k in ("RANKS19", "BIRTHS19")))
        self.assertTrue(bind._INODE + repr(inv["file"]) in out[bind._JOB])
        revision = site["floor"]["revision"]
        self.assertTrue(f"row['revision'] in ({revision}, {revision + 2})" in out[bind._JOB])
        self.assertTrue(f"eq19('revision',{revision},first['revision'])" in out[bind._STAGE])
        for key in (bind._JOB, bind._INVENTORY, bind._CONTROL):
            self.assertTrue(f"eq19('unknown',{site['last_seen']['unknown']},row['unknown'])" in out[key])
        marker = "def operator_context("
        self.assertTrue(out[bind._CONTROL].split(marker)[1] == original[bind._CONTROL].split(marker)[1])
        with self.assertRaises(ValueError):
            bind.adapt(out, self.postcheck, self.status)

    def test_source_and_status_mismatch(self):
        for key in bind._PINS:
            with self.subTest(key=key), self.assertRaises(ValueError):
                bind.adapt(self.files | {key: self.files[key] + "\n"}, self.postcheck, self.status)
        job = self.files[bind._JOB]
        for prefix in bind._JOB_FIELDS:
            damaged = job.replace("\n" + prefix, "\n " + prefix, 1)
            with self.assertRaises(ValueError):
                bind.adapt(self.files | {bind._JOB: damaged}, self.postcheck, self.status)
        for field in ("unknown", "generation", "candidate", "open", "service_unchanged"):
            bad = self.status | {"data": self.status["data"] | {field: None}}
            with self.assertRaises(ValueError):
                bind.adapt(self.files, self.postcheck, bad)
        with self.assertRaises(ValueError):
            bind.adapt(self.files, self.postcheck + "\n", self.status)


if __name__ == "__main__":
    unittest.main()
