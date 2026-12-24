# SPDX-License-Identifier: MIT
"""Compile all attachments offline using a mock origin. No guest or operator entry."""
import ast
import base64
import hashlib
import lzma
import os
from pathlib import Path
import runpy
import tempfile
import unittest


builder = runpy.run_path(str(Path(__file__).with_name("build.py")))
SOURCE = os.getenv("UPGRADE241_SOURCE")
SCALE = os.getenv("UPGRADE241_SCALE")


@unittest.skipUnless(SOURCE and SCALE, "private inputs")
class TestAssembly(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, cls.manifest = builder["build"](Path(SOURCE), Path(SCALE) / "scope238")

    def test_hashes_and_guests(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp).resolve()
            for name, contents in {**self.data, "release.sha256": self.manifest}.items():
                file = out / name
                file.parent.mkdir(exist_ok=True)
                file.write_bytes(contents)
                file.chmod(0o600)
            c = runpy.run_path(str(out / "controller.py"))
            files = c["verify"](hashlib.sha256(self.manifest).hexdigest())
            self.assertEqual(self.data, files)
            package = c["Bundle"](files)
            inventory = package.build("inventory")
            # Use synthetic counter increments after the saved baseline.
            tree = ast.parse(inventory)
            calls = [x for x in ast.walk(tree) if isinstance(x, ast.Call)
                     and isinstance(x.func, ast.Name) and x.func.id == "eq19"]
            floors = {c.args[0].value: c.args[3].comparators[0].value
                      for c in calls if len(c.args)==4 and isinstance(c.args[3],ast.Compare)
                      and isinstance(c.args[3].comparators[0],ast.Constant)}
            known = {c.args[0].value: c.args[1].value for c in calls if len(c.args)==3
                     and isinstance(c.args[1],ast.Constant)}
            at = floors["at"] + 100
            row = dict(pid=package.expect["PROXY"], generation=package.expect["APPGEN"],
                       interval=None, pending=0, active=0, admitted=floors["admitted"],
                       completed=floors["admitted"]-known["unknown"], at=at,
                       unknown=known["unknown"], refused=floors["refused"], revision=known["revision"])
            snap = dict(origin=row,begin=at-1,end=at+1)
            for bad in (dict(revision=row["revision"]+1),dict(at=at-100),
                        dict(unknown=row["unknown"]+1,completed=row["completed"]-1)):
                with self.assertRaises(AssertionError):
                    c["Bundle"](files).bind(dict(snap,origin=dict(row,**bad)))
            package.bind(snap)
            for name in c["STEPS"]:
                text = inventory if name == "inventory" else package.build(
                    name,[3,7],pre={"last":12,"ended":123},submitted=456,
                    saved={"mock":1} if name=="clean" else None)
                wrapper = c["instrument"](text,stage=name=="stage")
                compile(text, name, "exec")
                compile(wrapper, name, "exec")
                self.assertLess(len(wrapper.encode()),60000,name)
                if name not in ("stage","inventory"):
                    self.assertIn("module_stat=" + repr(package.expect["file"]), text)
                if name == "stage":
                    blob, = [v.value for v in ast.walk(ast.parse(wrapper))
                             if isinstance(v,ast.Constant) and type(v.value)==bytes]
                    self.assertEqual(lzma.decompress(base64.b85decode(blob)),text.encode())
                    data, = [ast.literal_eval(node.value) for node in ast.parse(text).body
                             if isinstance(node,ast.Assign) and getattr(node.targets[0],"id",None)=="data"
                             and isinstance(node.value,ast.Dict)]
                    self.assertTrue(all(data[k]==files["release/"+k] for k in c["GUEST"]))

    def test_recovery_bindings(self):
        job = self.data["release/job.py"]
        self.assertIn(hashlib.sha256(job).hexdigest().encode(),self.data["release/post.py"])
        self.assertIn(b"watch-ready",self.data["finish/finish.py"])
        self.assertIn(b"watch-ready",job)
        self.assertNotIn(b"NextElapseUSecMonotonic",job)
        self.assertNotIn(b"--on-active=",job)
        self.assertNotIn(b"+310)",job)
        self.assertIn(b"ready241(True)",job)
        self.assertIn(b"restored241()",job)
        self.assertIn(b"watchpost241()",job)
        self.assertIn(f"ISSUE241={builder['PREPARE']+builder['FINISH']}".encode(),self.data["controller.py"])
        self.assertTrue(all((b"="+repr(hashlib.sha256(self.data["release/"+k]).hexdigest()).encode()) in job
                            for k in ("old.py", "new.py")))
        self.assertIn(b"TOTAL241+16",self.data["controller.py"])
        self.assertNotIn(b"=300",self.data["controller.py"])

    def test_aborted_before_verifier_needs_fresh_service_evidence(self):
        controller=ast.parse(self.data["controller.py"])
        predicates=[n for n in controller.body if isinstance(n,ast.FunctionDef)
                    and n.name in ("check_result","aborted_before_verifier")]
        ns={"NS":10**9}
        exec(compile(ast.Module(body=predicates,type_ignores=[]),"<predicates>","exec"),ns)
        rows={k:dict(t=[0,1]) for k in ("origin","start","startup","budget","opened",
                                        "released","failure","ended")}
        files={"new.py":"candidate","old.py":"baseline"}
        out=dict(rows=rows,mode="audit",identity=[3,5],clean=False,gone=True,health=[200,200,401],
                 protection=True,hashes=files,resources=dict(mode="idle",proof=True),
                 restricted=False,cut=False,committed=False,now=[0,2],
                 returned=dict(restarted=False,digest="baseline"))
        def review(**replace):
            ns["check_result"](dict(out,**replace),files,[3,5],"audit")
        review()
        for bad in (dict(restricted=True),dict(gone=False),dict(protection=False),
                    dict(health=[503,503,401]),dict(rows=dict(rows,entry={})),
                    dict(rows=dict(rows,**{"verifier-ready":{}})),
                    dict(returned=dict(restarted=True,digest="baseline"))):
            with self.assertRaises(AssertionError):
                review(**bad)
        # A late but valid normal report still has time to reach audit.
        normal=dict(rows, result={}, **{"verifier-ready":{},"rescue-end":{}})
        review(rows=normal, now=[0,270*10**9])
        with self.assertRaises(AssertionError):
            review(rows=normal, now=[0,500*10**9])

    def test_watch_is_bound_before_restriction(self):
        tree = ast.parse(self.data["release/job.py"])
        functions = {n.name:n for n in tree.body if isinstance(n,ast.FunctionDef)}
        def calls(fn):
            return {c.func.id:c.lineno for c in ast.walk(functions[fn])
                    if isinstance(c,ast.Call) and isinstance(c.func,ast.Name)}
        steps=calls("transaction")
        self.assertLess(steps["arm58"],steps["bind_reader241"])
        self.assertLess(steps["bind_reader241"],steps["bind55"])
        self.assertLess(steps["bind_reader241"],steps["mapping"])
        self.assertLess(steps["ready241"],steps["open53"])
        recovery=calls("restore53")
        self.assertLess(recovery["restored241"],recovery["open53"])
        self.assertFalse(any(isinstance(n,ast.ExceptHandler) for n in ast.walk(functions["restore53"])))
        for fn in ("mapping","handover5","finish_rules"):
            self.assertIn("readers48",ast.unparse(functions[fn]))


if __name__ == "__main__":
    unittest.main()
