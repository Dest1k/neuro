"""Stop at a fake commit. No live imports, socket reads or rule installation."""
import ast
from pathlib import Path
import runpy
import sys
import unittest
from types import SimpleNamespace


class Reached(Exception):
    pass


class BeforeCommit(unittest.TestCase):
    def setUp(self):
        self.obs = fixtures["Observation"](view(pending),view(ok))
        self.steps = []
        self.last = view(ok)
        self.delay = 0
        self.drop = False
        self.obs.close = lambda:self.steps.append("closed")
        def verify(config,check=False):
            self.assertTrue(check)
            self.steps.append("syntax")
        def fresh():
            self.steps.append("second")
            if self.drop:
                self.obs.changed=True
            self.obs.clock += self.delay
            return self.last
        def boundary(n):
            self.assertEqual(n,1)
            self.steps.append("commit")
            raise Reached
        self.env = dict(re=fixtures["re"],IPv4Address=fixtures["IPv4Address"],
                        address=fixtures["VIP"],PROXY=fixtures["PID"],NS=fixtures["NS"],
                        now=lambda:self.obs.clock,require_active=self.obs.active,
                        Admission=lambda:self.obs,raw_front=self.obs.raw,
                        direct=lambda:self.steps.append("paired"),rules=lambda peers,scope:peers,
                        ncheck=verify,collector=lambda plan:"scope",ac=SimpleNamespace(
                            status=lambda:dict(unknown=False)),text=lambda *args:fresh(),commit=boundary)
        exec(program,self.env)

    def verify(self,expected):
        with self.assertRaises(expected):
            self.env["cut_and_drain"]({},"scope",fixtures["GO"])
        self.assertEqual(self.steps,["paired","syntax","second"]+
                         (["commit"] if expected is Reached else [])+["closed"])

    def test_strict_second(self):
        self.verify(Reached)

    def test_spare_time(self):
        self.delay=3_249_999_999
        self.verify(Reached)
        self.setUp()
        self.delay=3_250_000_000
        self.verify(AssertionError)

    def test_accept_before_commit(self):
        self.drop=True
        self.verify(AssertionError)

    def test_changed_second(self):
        self.last=view(ok.replace("sk:5c","sk:5d"))
        self.verify(AssertionError)

    def test_lost_counter_at_second(self):
        self.last=view(pending)
        self.verify(ValueError)


if __name__=="__main__":
    fixtures=runpy.run_path(str(Path(__file__).with_name("test_eligible.py")))
    view,ok,pending=map(fixtures.get,("view","OK","RECEIVED"))
    site=ast.literal_eval(ast.parse(Path(sys.argv.pop(1)).read_bytes()).body[1].value)
    names={"_need","_ip","_number","_field","front","_snapshot","retained","eligible_front",
           "connections","cut_and_drain"}
    fns=[f for f in ast.parse(site).body if getattr(f,"name",None) in names]
    assert len(fns)==len(names)
    program=compile(ast.Module(body=fns,type_ignores=[]),"checked_site","exec")
    unittest.main()
