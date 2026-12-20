"""PAIR7 telemetry regression. Only pinned definitions and simulated I/O are used."""
import ast
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import sys
from types import SimpleNamespace as Box
import unittest

CURL = "52d94698e64cbcfc0e2432e7c54d324e5bac268ba0e559856fa7322e5a4e8fc1"
NS = 10**9
PINS = {
    "monitor.py": (("clock", "sha", "st", "children", "named", "scope", "record"),
                   "4510df3bebe7d8eda35724d6316dbb5d08bc8aef1489ccea5904657926220bc1"),
    "preflight.py": (("_require", "_metrics"),
                     "7bd40af6ae24b142e298550983cca4881459da1abe0091b7b8eb738bf74f5973"),
    "guest.py": (("MetricsRead",),
                 "3276a39516801b46b49d2d4de35ad6fa142d4977732aa680193218f8901f80f0"),
}


def extract(name, data):
    names, signature = PINS[name]
    lines = data.splitlines(keepends=True)
    nodes = [n for n in ast.parse(data.decode()).body if getattr(n, "name", None) in names]
    if tuple(n.name for n in nodes) != names or any(
            type(n) not in (ast.FunctionDef, ast.ClassDef) or n.decorator_list for n in nodes):
        raise ValueError("unexpected definitions")
    blocks = [b"".join(lines[n.lineno-1:n.end_lineno]) for n in nodes]
    if hashlib.sha256(b"\0".join(blocks)).hexdigest() != signature:
        raise ValueError("unreviewed telemetry code")
    return compile(b"\n".join(blocks).decode(), name, "exec")


class MetricsTests(unittest.TestCase):
    def setUp(self):
        sim = self
        self.tick = NS
        self.interval = 10*NS
        self.birth = 456
        self.session = 789
        self.command = "sh"
        self.owner = 1000
        self.network = 1
        self.alive = True
        self.match = True
        self.binary = b"reviewed fixture"
        self.args = expected_args

        def advance(_):
            sim.tick += sim.interval

        def sha(blob):
            # The signed package and its member hash are checked separately.
            return CURL if blob == b"reviewed fixture" else hashlib.sha256(blob).hexdigest()

        class Proc(PurePosixPath):
            def glob(self, _):
                return [self/"101"]

            def read_bytes(self):
                if self.name == "curl":
                    return sim.binary
                if self.name == "cmdline":
                    return sim.args
                if self.name == "boot_id":
                    return b"fixture boot"
                raise AssertionError(self.name)

            def read_text(self):
                pid = self.parts[2]
                if self.name == "stat":
                    ppid = {"101": 1, "102": 101}.get(pid, 102)
                    generation = sim.birth if pid == "101" else 10
                    return f"{pid} (sim) S {ppid} " + "0 "*17 + str(generation)
                if self.name == "comm":
                    return {"101": "sshd", "102": sim.command}.get(pid, "curl")
                if self.name == "cgroup":
                    return f"/session-{sim.session}.scope"
                if self.name == "children":
                    return "102" if pid == "101" else ("103" if sim.tick == NS else "104")
                raise AssertionError(self.name)

            def stat(self):
                return Box(st_uid=sim.owner if self.name == "102" else 1000, st_ino=sim.network)

            def samefile(self, other):
                return sim.match and self.name == "exe" and other.name == "curl"

        poll = Box(register=lambda *_: None, poll=lambda _: [] if sim.alive else [(101, 1)])
        self.scope = dict(
            P=Proc, re=re, METRICS=None, ac=Box(sha=sha),
            os=Box(pidfd_open=int, stat=lambda _: Box(st_ino=1)),
            select=Box(poll=lambda: poll, POLLIN=1),
            hashlib=Box(sha256=lambda data: Box(hexdigest=lambda: sha(data))),
            time=Box(monotonic_ns=lambda: self.tick, time_ns=lambda: self.tick,
                     sleep=advance, monotonic=lambda: self.tick/NS))
        for code in definitions:
            exec(code, self.scope)
        self.scope["need"] = self.scope["_require"]
        self.boot = sha(b"fixture boot")

    def snapshot(self):
        return json.loads(json.dumps(self.scope["record"]()))

    def reader(self):
        self.scope["METRICS"] = self.scope["_metrics"](self.snapshot(), self.boot)
        return self.scope["MetricsRead"]()

    def test_exact(self):
        reader = self.reader()
        self.assertEqual(self.scope["METRICS"], [101, 456, 789])
        self.assertTrue(reader.exact(104))
        self.assertFalse(reader.exact(104))
        self.tick += 10*NS
        self.assertTrue(reader.exact(105))

    def test_monitor_mismatch(self):
        self.binary = b"other binary"
        row = self.snapshot()
        self.assertIs(row["trusted"], False)
        self.assertEqual(row["events"], [])
        with self.assertRaises(RuntimeError):
            self.scope["_metrics"](row, self.boot)

    def test_guest_mismatch(self):
        self.scope["METRICS"] = self.scope["_metrics"](self.snapshot(), self.boot)
        self.binary = b"replaced between checks"
        with self.assertRaisesRegex(RuntimeError, "telemetry binary"):
            self.scope["MetricsRead"]()

    def test_interval(self):
        for seconds in (9, 11):
            self.tick, self.interval = NS, seconds*NS
            with self.assertRaisesRegex(RuntimeError, "cadence"):
                self.reader()

    def test_pidfd_closed(self):
        self.alive = False
        with self.assertRaises(RuntimeError):
            self.reader()

    def test_other_boot(self):
        with self.assertRaises(RuntimeError):
            self.scope["_metrics"](self.snapshot(), "different")

    def test_mixed_generations(self):
        row = self.snapshot()
        row["events"][1][1][1] += 1
        with self.assertRaises(RuntimeError):
            self.scope["_metrics"](row, self.boot)

    def test_new_parent(self):
        self.reader()
        self.birth += 1
        with self.assertRaisesRegex(RuntimeError, "metrics origin"):
            self.scope["MetricsRead"]()

    def test_foreign_process(self):
        reader = self.reader()
        for key, value in (("session", 888), ("birth", 777), ("command", "other"),
                           ("owner", 999), ("network", 2), ("match", False),
                           ("args", b"wrong arguments")):
            with self.subTest(key=key):
                previous = getattr(self, key)
                setattr(self, key, value)
                self.assertFalse(reader.exact(104))
                setattr(self, key, previous)
        self.assertTrue(reader.exact(104))


def run(sources):
    global definitions, expected_args
    definitions = [extract(key, sources[key]) for key in PINS]
    # The pinned monitor supplies its exact argument vector as fixture data.
    vector, = [v for v in ast.walk(ast.parse(sources["monitor.py"].decode()))
               if isinstance(v, ast.List) and v.elts and getattr(v.elts[0], "value", None) == b"curl"]
    expected_args = b"\0".join(ast.literal_eval(vector))
    tests = unittest.defaultTestLoader.loadTestsFromTestCase(MetricsTests)
    return unittest.TextTestRunner().run(tests).wasSuccessful()


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    if not run({name: (folder/name).read_bytes() for name in PINS}):
        raise SystemExit(1)
