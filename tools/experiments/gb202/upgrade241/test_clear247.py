# SPDX-License-Identifier: MIT
"""Offline verification only. No operator context, network or live job."""
import hashlib
import json
import os
from pathlib import Path
import runpy
import tempfile
import unittest


here = Path(__file__).resolve().parent
c = runpy.run_path(str(here / "clear247.py"))
base = os.environ.get("CLEAR247_BASE")


class OpenCheck(unittest.TestCase):
    def simulate(self, result, keep=True):
        sent = []
        def connection(path, record):
            def query(name, target, code, timeout):
                sent.append((target, code, timeout))
                record(path, name + ".intent", {"sha256": c["digest"](code.encode())})
                if keep:
                    record(path, name, {"data": result})
                return result
            return query
        fake = dict(connection=connection, digest=c["digest"], json=json,
                    QUERY247="pass", Unconfirmed=RuntimeError,
                    save=lambda p, d: p.write_text(json.dumps(d)), read=Path.read_bytes)
        exec(c["part"]("jobs").VALID + c["_PREFLIGHT"], fake)
        with tempfile.TemporaryDirectory() as work:
            try:
                return fake["clear_jobs247"](Path(work), "probe")
            finally:
                self.assertEqual(sent, [("guest", "pass", 6)])

    def test_confirmed(self):
        for state in ({"class":"none","state":"none","count":0},
                      {"class":"mixed","state":"running","count":2}):
            self.assertEqual(self.simulate(state), state)

    def test_unknown(self):
        for state in (None, {}, {"count":0}, {"class":"none","state":"none","count":False},
                      {"class":"private","state":"running","count":1}):
            with self.assertRaises((AssertionError, RuntimeError)):
                self.simulate(state)
        with self.assertRaises(FileNotFoundError):
            self.simulate({"class":"none","state":"none","count":0}, False)

    def test_compact(self):
        text = "a=1\nb=2\n# test\ns='''one\n#in string\ntwo'''\n"
        self.assertEqual(c["compact_job"](text), text.replace("# test", ""))


@unittest.skipUnless(base, "private release required for assembly")
class NewRelease(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, cls.manifest = c["build"](Path(base))

    def test_inherited_assembly(self):
        original = runpy.run_path(str(here / "test_build.py"))["TestAssembly"]
        for name in unittest.defaultTestLoader.getTestCaseNames(original):
            case = original(name)
            case.data, case.manifest = self.data, self.manifest
            getattr(case, name)()

    def test_only_intended_inputs_changed(self):
        changed = {k for k, v in self.data.items() if (Path(base) / k).read_bytes() != v}
        self.assertEqual(changed, {"release/job.py", "release/post.py", "controller.py",
                                   "release/dry.inc", "release/ready.inc"})
        self.assertNotEqual(hashlib.sha256(self.manifest).hexdigest(), c["BASE"])
        text = self.data["controller.py"].decode()
        scope = text[text.index("def perform_upgrade("):]
        steps = ["guard(before)", "queue=clear_jobs247(", "if queue['count']:",
                 "guard(before)", "predecessor241(s)", "root.mkdir", "save(root/'intent.json'",
                 "s.append_record(meta", "save(spend", "outcome=flow("]
        pos = 0
        for step in steps:
            pos = scope.index(step, pos) + len(step)
        self.assertIn("operation='S26-G03-'", scope)
        self.assertNotIn("S26-G02", scope)
        self.assertIn("result241(s,'UPGRADE241-RESULT1')", text)
        self.assertIn("s.event+'-CLEAR247'", text)
        self.assertIn("reply+'-CLEAR247-RESULT1.json'", text)
        self.assertIn("s.p/'g02'", text)
        self.assertIn("s.p/'g03'", scope)


if __name__ == "__main__":
    unittest.main()
