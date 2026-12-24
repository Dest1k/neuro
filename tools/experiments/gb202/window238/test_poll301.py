# SPDX-License-Identifier: MIT
"""Compile only the standalone wait loop, with an in-memory clock and inputs."""
import ast
from hashlib import sha256
from itertools import count
import os
from pathlib import Path
import sys
import textwrap
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import poll301
from tools.experiments.gb202.window238.test_advance290 import parser


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


class Meter(unittest.TestCase):
    def test_exact_span_exceptions_propagate(self):
        for arg, fn in [(0, lambda x: b"old"), (b"new", lambda x: []), (.005, lambda x: None)]:
            total = [0, 0, 0]
            clock = iter((1, 18)).__next__
            self.assertEqual(poll301.measured301(fn, total, clock)(arg), fn(arg))
            self.assertEqual(total, [1, 17, 0 if arg == .005 else 3])
        with self.assertRaises(OSError):
            poll301.measured301(lambda path: (_ for _ in ()).throw(OSError()), [0]*3, lambda: 0)("x")

    def test_changed_sources_rejected(self):
        with self.assertRaises(ValueError):
            poll301.worker("foreign")
        for leg in ("A", "B"):
            with self.assertRaises(ValueError):
                poll301.adapt("foreign", leg, "/test/astra-scale26-poll301", "a"*64)


@unittest.skipUnless("WINDOW238_B58" in os.environ, "local B58 worker required")
class Poll(unittest.TestCase):
    def setUp(self):
        root = Path(os.environ["WINDOW238_B58"])
        source = (root / "release/worker25.py").read_text()
        worker = poll301.worker(source)
        self.assertEqual(sha256(worker.encode()).hexdigest(), poll301.WORKER)
        self.assertIn("            del prior299", worker)
        start = "            t7 = clock()\n            need(self.once291"
        end = "    def _cancel_rank("
        self.assertEqual(worker[worker.index(start):worker.index(end)].replace(
            "        self.report['poll301'] = self.poll301\n", ""),
            source[source.index(start):source.index(end)])
        functions = [node for node in ast.parse(worker).body if isinstance(node, ast.FunctionDef)
                     and node.name in ("advance", "progress299", "measured301")]
        self.assertEqual(len(functions), 3)
        fragment = worker[worker.index("            loops = ready_ns = 0"):worker.index(start)]
        self.wait = compile(ast.Module(functions + ast.parse(textwrap.dedent(fragment)).body, []),
                            "<isolated poll>", "exec")
        self.parse = parser(root / "worker-preserved/worker25")
        self.calls = []
        self.sleeps = []
        self.readiness = []
        self.fresh = []
        self.one = b"NPROG1 10 5 0\n"
        self.two = self.one + b"NPROG1 11 5 0\n"

    def replay(self, rounds, expiry=None):
        def read(path):
            self.calls.append(path)
            return rounds[len(self.readiness)-1][path]

        def ready():
            self.readiness.append(1)
            if len(self.readiness) > len(rounds):
                self.fail("unexpected retry")

        def current(*args):
            self.fresh.append(1)
            return len(self.fresh) != expiry

        def need(value, reason):
            if not value:
                raise ValueError(reason)

        lib = SimpleNamespace(verify_fleet_window=SimpleNamespace(_progress=lambda b, r: self.parse(b)),
                              gpu0_bridge=SimpleNamespace(boot=lambda: 0))
        obj = SimpleNamespace(lib=lib, bridge=SimpleNamespace(current=current), _ready=ready,
                              outputs=dict(enumerate(range(4))), poll301=[])
        scope = dict(self=obj, ticket=SimpleNamespace(epoch=2), edge=10, clock=count().__next__,
                     time=SimpleNamespace(sleep=self.sleeps.append), read_output=read, need=need)
        exec(self.wait, scope)
        self.assertNotIn("prior299", scope)
        return obj.poll301

    def test_mixed_visits(self):
        end = [self.two]*4
        totals = self.replay([[self.one]*4, [self.two, self.two, self.one, self.one], end])
        self.assertEqual(self.calls, [0, 0, 1, 2, 0, 1, 2, 3])
        self.assertEqual(self.sleeps, [.005, .005])
        self.assertEqual(self.readiness, self.fresh)
        self.assertEqual(len(self.fresh), 3)
        self.assertEqual(totals, [dict(epoch=2, read=[8, 8, 2*len(self.one)+6*len(self.two)],
                                       parse=[8, 8, 4*len(self.two)], sleep=[2, 2, 0])])

    def test_expiry_precedes_second_read(self):
        with self.assertRaisesRegex(ValueError, "late HOLD"):
            self.replay([[self.one]*4, [self.two]*4], expiry=2)
        self.assertEqual(self.calls, [0])
        self.assertEqual(self.sleeps, [.005])

    def test_changed_ready_prefix_rejected(self):
        with self.assertRaises(ValueError):
            self.replay([[self.two, self.one, self.one, self.one], [self.two.replace(b" 5 ", b" 4 ")]*4])
        self.assertEqual(self.calls, [0, 1, 0])


@unittest.skipUnless(all("WINDOW238_"+k in os.environ for k in ("KIT294","KIT301","A47","B58")),
                     "local archives required")
class Assembly(unittest.TestCase):
    def test_binding(self):
        old, new, a, b = [Path(os.environ["WINDOW238_"+k]) for k in ("KIT294","KIT301","A47","B58")]
        self.assertEqual(digest(new / "SHA256SUMS"),
                         "aaa14a4efe76be8abf650a935d445ef54dbd3a8bee852fc0b73137f77a848fa9")
        self.assertEqual(digest(a / "success-evidence.json"), poll301.FIRST)
        self.assertEqual(digest(b / "success-evidence.json"), poll301.PROOF)
        self.assertEqual(digest(b / "worker-closed.json"), poll301.CLOSED)
        self.assertEqual(digest(b / "retire/verify.json"), poll301.ORIGIN)
        for leg in ("A", "B"):
            text = poll301.adapt((old / leg / "session81.py").read_text(), leg, new,
                                 digest(new / leg / "build81.py"))
            self.assertEqual(text, (new / leg / "session81.py").read_text())
            self.assertIn("known('REVERSE297-RESULT1',event)", text)
            self.assertIn("generation!=get(p/'b58/binding.json')", text)
            if leg == "B":
                self.assertIn(poll301.WORKER, text)
                self.assertIn("assert (name,leg,ref)==('b59', 'B', None)", text)
                self.assertIn("_pair_link(last,get(last/'binding.json'),p/'a47')", text)
            else:
                self.assertIn("assert (name,leg,ref)==('a48', 'A', 'b59')", text)
