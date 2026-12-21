"""Fault fixtures for WINDOW1. No guest initialization or real command runs."""
import ast
import json
from pathlib import Path
import runpy
import tempfile
from types import SimpleNamespace as Box
import unittest

HERE = Path(__file__).parent
N = "bc55-"+"1"*24
NS = 10**9


def function(source, name, env):
    fn, = [x for x in ast.parse(source).body if getattr(x,"name",None)==name]
    exec(compile(ast.Module(body=[fn],type_ignores=[]),"isolated","exec"),env)
    return env[name]


class Window(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.api = runpy.run_path(str(HERE/"window.py"))
        self.clock = 10*NS
        self.commands = []
        self.table = False
        def fake(*args):
            if args[1] == "list":
                return "table ip "+self.api["table"](N) if self.table else ""
            self.assertEqual(args[1:],("delete","table","ip",self.api["table"](N)))
            self.commands.append("open")
            self.table=False
        g = self.api["post"].__globals__
        g.update(BASE=self.base,TRIAL=self.base,command=fake,now=lambda:self.clock)
        self.g = g
        g["record"]("plan",dict(issue=N))

    def test_independent(self):
        self.g["record"]("entry",dict(start=1))
        self.table=True
        self.g["validate"] = lambda _:self.assertFalse(self.table)
        def lost(plan):
            self.assertTrue(self.g["have"]("opened"))
            raise RuntimeError("no site dependencies")
        self.g["site"]=lost
        with self.assertRaisesRegex(RuntimeError,"no site"):
            self.g["post"](N)
        self.assertEqual(self.commands,["open"])
        self.assertFalse(self.g["have"]("verified"))

    def test_no_entry(self):
        self.g["post"](N)
        self.assertTrue(self.g["have"]("no-cut"))
        self.assertEqual(self.commands,[])

    def test_duplicate(self):
        self.g["record"]("go",{})
        with self.assertRaises(FileExistsError):
            self.g["record"]("go",{})

    def test_recall(self):
        for suffix in ("cancel","post","release","complete","failure"):
            mark = self.base/(N+"."+suffix)
            mark.touch()
            self.assertTrue(self.api["revoked"](N))
            mark.unlink()

    def test_stock(self):
        state = dict(benchmark_hold=False,gpu_unknown=False,unknown=[],miner_resume_hold=False,
                     miner_running=True,srb_state="running",miner_paused=False)
        frozen = [0]
        fake = dict(ac=Box(status=lambda:state),status_ok=lambda _:None,b=Box(frozen=lambda:frozen[0]),
                    identities=lambda:None,resumed=lambda:123,sp=Box(DEVNULL=0,run=lambda *a,**k:Box(returncode=1)))
        stock = function((HERE/"site.inc").read_text(),"stock",fake)
        self.assertTrue(stock())
        for paused,value in ((True,1),(True,0),(False,1)):
            state["miner_paused"]=paused
            frozen[0]=value
            self.assertFalse(stock())
            self.assertTrue(stock(False))
        state.update(benchmark_hold=True)
        self.assertFalse(stock(False))

    def test_drain(self):
        events=[]
        watched = Box(watch=lambda _:[],count=lambda:0,close=lambda:events.append("closed"))
        working = dict(complete=True,unknown=0,clients=0,active=0,queued=0,paused=False,busy=False,frozen=0)
        scope=dict(Admission=lambda:watched,connections=lambda:{},direct=lambda:None,
                   rules=lambda *a:"rules",ncheck=lambda *a:events.append("check" if len(a)>1 else "cut"),
                   collector=lambda a:1,ac=Box(status=lambda:working),commit=lambda n:NS,
                   now=lambda:2*NS,NS=NS,record=lambda key,value:events.append(key),require_active=lambda:None,
                   text=lambda *a:"",during=lambda *a:{},address="unused",PROXY=1,tcp28=lambda:True,
                   retained=lambda a,b:True,demand=lambda:working,clear26=lambda v:None,
                   stock=lambda:True,generations=lambda _: [1,2])
        drain=function((HERE/"site.inc").read_text(),"cut_and_drain",scope)
        self.assertEqual(drain({},1),NS)
        self.assertEqual(events,["check","cut","cut","drained","closed"])
        events.clear()
        watched.watch=lambda _:[1] if "cut" in events else []
        with self.assertRaises(AssertionError):
            drain({},1)
        self.assertNotIn("drained",events)
        self.assertEqual(events[-1],"closed")
        events.clear()
        working["unknown"]=1
        with self.assertRaises(AssertionError):
            drain({},1)
        self.assertNotIn("cut",events)

    def test_stage_deadlines(self):
        plan = dict(issue=N,boot="A")
        (self.base/"stat").write_text("1 (worker) S "+"1 "*19)
        for key,obj in [("plan",plan),("armed",dict(pid=1,birth="1")),("drained",dict(start=NS))]:
            (self.base/(key+".json")).write_text(json.dumps(obj))
        def need(ok,reason):
            if not ok:raise RuntimeError(reason)
        gate=function((HERE/"guard.inc").read_text(),"window8",dict(
            P=lambda *args:self.base if len(args)==1 else self.base/'stat',CONFIG=plan,json=json,NS=NS,boot_ns=lambda:self.clock,need=need))
        gate(N,24)
        with self.assertRaises(RuntimeError):gate("other")
        self.clock=25*NS
        with self.assertRaises(RuntimeError):gate(N,24)
        gate(N)
        self.clock=81*NS
        with self.assertRaises(RuntimeError):gate(N)
        self.clock=13*NS
        (self.base/"closing.json").touch()
        with self.assertRaises(RuntimeError):gate(N)
        (self.base/"closing.json").unlink()
        (self.base/"stat").write_text("1 (worker) Z "+"1 "*19)
        with self.assertRaises(RuntimeError):gate(N)
        (self.base/"stat").write_text("1 (worker) S "+"1 "*19)
        (self.base/"open.json").touch()
        with self.assertRaises(RuntimeError):gate(N)


if __name__ == "__main__":
    unittest.main()
