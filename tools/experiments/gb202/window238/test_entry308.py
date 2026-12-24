# SPDX-License-Identifier: MIT
"""Compare packed commands in memory. Never send or execute an operator command."""
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import builder259, entry308


class Entry(unittest.TestCase):
    def setUp(self):
        self.ready = {"at": 50, "gate": {"at": 40}}
        self.data = dict(history=[{"at": 40}, {"at": 135}], t=[1, 200], entry308=[60, 2, 61],
                         clock306=[[100+i*10, 10+i*3, 102+i*10] for i in range(6)])

    def test_partition(self):
        row = entry308.analyze(self.ready, self.data)
        self.assertEqual(row["to_first_sample_ns"], row["to_entry_ns"] + row["entry_to_load_ns"])
        self.assertEqual(row["off_cpu_ns"]["entry_to_load"], (31, 34))
        self.assertEqual(row["thread_ns"]["entry_to_load"], 8)

    def test_missing_and_incompatible_observations(self):
        for entry in (None, [], [49, 1, 51], [52, 11, 55], [91, 0, 105], [99, 0, 100]):
            with self.assertRaises(ValueError):
                entry308.analyze(self.ready, self.data | {"entry308": entry})

    def test_only_known_templates(self):
        for leg in ("A", "B", "C"):
            with self.assertRaises(ValueError):
                entry308.adapt("", "", leg)

    @unittest.skipUnless("WINDOW238_A50" in os.environ and "WINDOW238_B61" in os.environ,
                         "requires archived launch commands")
    def test_packed_launch(self):
        for leg, name in (("A", "A50"), ("B", "B61")):
            root = Path(os.environ["WINDOW238_" + name])
            def get(filename):
                return json.loads((root / (filename + ".json")).read_bytes())
            bind = get("binding")
            manifest = (root / "release.sha256").read_bytes()
            self.assertEqual(sha256(manifest).hexdigest(), bind["version"])
            files = {}
            for line in manifest.decode().splitlines():
                pin, path = line.split()
                files[path] = (root / path).read_bytes()
                self.assertEqual(sha256(files[path]).hexdigest(), pin)
            def bundle():
                packer = builder259.packer(files["controller.py"].decode())
                return packer["Bundle"](files, bind["operation"], bind["authority"], bind["version"])
            before = bundle()
            ctl, steps = entry308.adapt(files["controller.py"].decode(),
                                        files["release/steps.inc"].decode(), leg)
            files["controller.py"] = ctl.encode()
            files["release/steps.inc"] = steps.encode()
            # Hold the historical header constant to isolate the generator diff.
            after = bundle()
            stage, ready = [get("issue/" + step)["data"] for step in ("stage", "ready")]
            kwargs = dict(identity=stage["identity"], stamp=ready["at"], previous=ready["gate"])
            old = before.code("launch", **kwargs)
            self.assertEqual(sha256(old.encode()).hexdigest(), get("issue/launch.intent")["sha256"])
            observed = after.code("launch", **kwargs)
            self.assertEqual(observed, entry308.ENTRY + old.replace(
                "else {'clock306':clock306,", "else {'entry308':entry308,'clock306':clock306,"))
            self.assertLess(observed.index("entry308=sample306(time)"), observed.index("import os,sys,"))
            self.assertLess(observed.index("assert 0<g['bt']()-stamp<6*10**9"),
                            observed.index("g['launch53']"))
            self.assertEqual(before.code("stage"), after.code("stage"))
            self.assertLess(len(after.code("ready", identity=stage["identity"], previous=stage["gate"])
                                .encode()), 60000)
