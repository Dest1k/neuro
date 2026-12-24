# SPDX-License-Identifier: MIT
"""CPU-only fixtures for paired observations. Never execute the reader."""
import ast
from contextlib import ExitStack
from copy import deepcopy
import hashlib
import io
import ipaddress
import json
import os
from pathlib import Path
import re
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import adapter278, assemble252, render276
from margins import margins
from pairtime import paired
from test_assemble252 import templates
from test_site252 import ROOTS, SCALE


class Report(unittest.TestCase):
    def setUp(self):
        raw = Path(__file__).with_name("render276-relative.json").read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(),
                         "5cfbb1e54b85a46b01e53821101e4cc5fe72098ab3887c6d05226c4d17a87563")
        data = json.loads(raw)
        self.assertEqual(data["cleanup"], dict(exited=True, files=True, original=True, ready=True, table=True))
        self.assertEqual(data["result"]["reason"], "complete")
        self.rows = data["result"]["rows"]

    def test_order_and_sign(self):
        rows = deepcopy(self.rows)
        summary = paired(rows)
        self.assertEqual(rows, self.rows)
        self.assertEqual(summary, dict(
            deltas=(216537549, 202644178, 206583627, 208225180, 211016932, 207906933, 210783728, 203420047),
            ab_ns=209621056, ba_ns=207245280, median_ns=208066056.5, wins=8))
        rows[0], rows[1] = dict(rows[1], mode="plain"), dict(rows[0], mode="ids")
        self.assertEqual(paired(rows)["wins"], 7)
        self.assertEqual(paired(rows)["deltas"][0], -216537549)

    def test_bad_rows(self):
        for bad in (dict(matched=1), dict(command_ns=True), dict(mode="ids"), dict(total_ns=4), dict(extra=0)):
            with self.assertRaises(ValueError):
                paired([dict(self.rows[0], **bad)] + self.rows[1:])
        with self.assertRaises(ValueError):
            paired(self.rows[1:])

    def test_strict_boundaries(self):
        ms = 1_000_000
        writes = tuple((n*ms, n*ms) for n in (348,349,350,351))
        report = margins(0,150*ms,150*ms,350*ms,writes)
        self.assertEqual(report["limiting"], (0,1,2,3))
        self.assertEqual(report["first_late"], 2)
        self.assertEqual(report["rows"][3], (-ms,)*4)
        self.assertEqual(margins(0,200*ms,200*ms,999*ms,writes[:1])["missing"], 3)
        self.assertEqual(margins(0,0,0,ms,())["rows"], ())
        self.assertEqual(margins(0,ms,0,999*ms,())["limiting"], (2,))
        for bad in (((1,True),), ((1,4),(3,5)), ((0,0),)*5):
            with self.assertRaises(ValueError):
                margins(0,0,0,ms,bad)


def functions(text, names, context):
    nodes = [node for node in ast.walk(ast.parse(text))
             if isinstance(node, ast.FunctionDef) and node.name in names]
    if len(nodes) != len(names):
        raise ValueError("unexpected function count")
    exec(compile(ast.Module(nodes, []), "<offline functions>", "exec"), context)
    return context


IMAGE = os.getenv("WINDOW238_READER278")


@unittest.skipUnless(SCALE and all(ROOTS.values()) and IMAGE, "verified private templates and reader required")
class Binding(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.image = Path(IMAGE).read_bytes()
        cls.jobs = {}
        for leg, _, files, _ in templates(resume=True):
            raw = files["release/job.py"].decode()
            matcher = files["release/readback.py"]
            cls.jobs[leg] = adapter278.job(raw, matcher, leg)
            if leg == "B":
                cls.worker = adapter278.worker(files["release/worker25.py"].decode(), cls.image)
                cls.one = files["release/one.py"].decode()
                obj = {}
                exec(compile(matcher, "<pinned offline matcher>", "exec"), obj)
                cls.matcher = staticmethod(obj["match"])
                cls.plan = staticmethod(obj["_plan"])
                cls.hooks = obj["_HOOKS"]
                cls.original = raw

    def setUp(self):
        names = ["system.slice/unit%d.service" % i for i in range(5)]
        tag = "solmaintbase19"
        context = dict(tag=tag, TAG=tag, PORT=30000, readers48=names[:4], proxy48=names[4],
                       address="192.0.2.1", backend48="192.0.2.2", re=re, ipaddress=ipaddress)
        self.source = functions(self.jobs["B"], {"filter48","finish_rules","rules"}, context)["rules"](True, 90000)
        _, sets, _, chains = self.plan(self.source)
        self.assertEqual(sum(map(len, chains.values())), 18)
        rows = ["table ip " + tag + " {"]
        for name, addr in sets.items():
            rows.extend(["set " + name + " {", "type ipv4_addr", "flags timeout", "timeout 1m30s",
                         "elements = { " + addr + " expires 20s }", "}"])
        for name, hook, priority in self.hooks:
            rows.extend(["chain " + name + " {", f"type filter hook {hook} priority {priority}; policy accept;"])
            for left, verdict in chains[name]:
                rows.append(left.replace("tcp flags & (syn | ack) == syn", "tcp flags syn / syn,ack")
                            + " counter packets 0 bytes 0 " + verdict)
            rows.append("}")
        self.plain = "\n".join(rows + ["}"])
        self.ids = {name: 10000+i for i,name in enumerate(names)}
        self.numeric = render276.NAME.sub(lambda m: "socket cgroupv2 level 2 " + str(self.ids[m[2]]), self.plain)

    def test_shared_contract(self):
        self.assertEqual(*[assemble252.checks(job, self.one) for job in self.jobs.values()])
        self.assertEqual(self.jobs["B"].count("r=text(nft,'list','table','ip',tag)"),
                         self.original.count("r=text(nft,'list','table','ip',tag)")-1)
        self.assertNotIn("worker.resume(fresh26)", self.jobs["A"])
        with self.assertRaises(ValueError):
            adapter278.worker(self.worker, b"different")
        with self.assertRaises(ValueError):
            adapter278.job(self.original, b"different", "B")

    def read(self, raw, *, status=0, err=b"", mode=0o100700, image=None, source=None):
        # Fake the cgroup filesystem and child process. The actual generated
        # helper must validate metadata, bytes, two snapshots, level and order.
        fake = Mock(wraps=None)
        fake.O_DIRECTORY, fake.O_NOFOLLOW, fake.O_PATH, fake.O_CLOEXEC = 1,2,4,8
        fake.O_RDONLY, fake.O_NONBLOCK = 16,32
        fake.open.side_effect = lambda name, *a, **kw: self.ids.get("system.slice/"+str(name), 7)
        fake.fstat.side_effect = lambda fd: NS(st_dev=42, st_ino=fd, st_mode=mode, st_uid=0,
                                             st_nlink=1, st_size=len(self.image))
        fake.fdopen.return_value = io.BytesIO(self.image if image is None else image)
        child = Mock()
        child.run.return_value = NS(returncode=status, stderr=err, stdout=raw.encode())
        context = dict(os=fake, re=re, hashlib=hashlib, subprocess=child, ExitStack=ExitStack)
        fn = functions(self.worker, {"_read278"}, context)["_read278"]
        out = fn(Path("/fixture"), self.source if source is None else source, "solmaintbase19")
        self.assertEqual(child.run.call_args.args[0], ["/proc/self/fd/7"])
        return out

    def test_readback(self):
        self.assertEqual(self.read(self.numeric), self.plain)
        self.assertIs(self.matcher(self.source, self.plain, min_remaining_ms=20000, version="1.0.9"), True)
        for kw in (dict(status=1), dict(err=b"warning"), dict(mode=0o100750),
                   dict(image=b"x"*len(self.image)), dict(source=self.source.replace("unit0","unit1"))):
            with self.assertRaises(ValueError):
                self.read(self.numeric, **kw)
        for bad in (self.numeric.replace("level 2", "level 3",1), self.numeric.replace("10000", "10001",1),
                    self.numeric.replace("10000", "99999",1), self.numeric.replace("10000","",1),
                    self.numeric.replace("socket cgroupv2 level 2 10000", "")):
            with self.assertRaises(ValueError):
                self.read(bad)

    def test_full_match_after_translation(self):
        for bad in (self.numeric.replace("@local4", "@engine",1),
                    self.numeric.replace(" return", " drop",1), self.numeric + "\nextra",
                    self.numeric.replace("solmaintbase19","other"),
                    self.numeric.replace("expires 20s", "expires 19s999ms",1)):
            with self.assertRaises(ValueError):
                self.matcher(self.source, self.read(bad), min_remaining_ms=20000, version="1.0.9")

    def fresh(self, fail):
        # Run the actual callback with synchronous fork/join and controlled
        # changes after the isolation branch finishes and before the join.
        marks = {}
        def submit(fn):
            result = fn()
            marks["done"] = True
            return NS(result=lambda:result)
        pool = NS(submit=submit)
        from contextlib import nullcontext
        class Channel:
            def step(self):
                return "new" if marks.get("done") and fail=="demand" else "settled"
        def lease(*args):
            return (0,) if marks.get("done") and fail=="lease" else (1,)
        def check(source, text, **kw):
            self.assertEqual(kw, dict(min_remaining_ms=20000, version="1.0.9"))
            return dict(reason="mismatch") if fail=="truthy" else self.matcher(source, text, **kw)
        def now():
            return 180_000_000 if fail=="expiry" and "end" in marks else 0
        worker = NS(resume265={},read278=lambda *_:self.plain)
        context = dict(fresh88=marks, protect=lambda:True, have=lambda name:name!="verify-failed",
                       ch=Channel(), bt=now, reply=NS(lease=lease), marker=None, BID=None,
                       readrec=lambda _:dict(identity=[1]), lease=(), ThreadPoolExecutor=lambda _:nullcontext(pool),
                       time=NS(perf_counter_ns=now), worker=worker, ac=NS(status=lambda:None),
                       safe_status=lambda *_:True, metrics26=lambda:None, full_rules=self.source,
                       tag="solmaintbase19", match=check, left58=lambda _:15250000000, EARLY58=dict(alarm=1))
        return functions(self.jobs["B"], {"fresh26"}, context)["fresh26"]()

    def test_join(self):
        self.assertIs(self.fresh(None), True)
        for kind in ("demand", "lease", "expiry", "truthy"):
            with self.assertRaises(AssertionError):
                self.fresh(kind)
