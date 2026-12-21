"""Exercise the pre-arm selection on synthetic sockets and a simulated clock."""
import ast
from ipaddress import IPv4Address
from pathlib import Path
import re
import runpy
import sys
from types import SimpleNamespace
import unittest


FIXTURE = Path(__file__).resolve().parent.parent / "pair8_front" / "test_eligible.py"
f = SimpleNamespace(**runpy.run_path(str(FIXTURE)))
NS = f.NS


def extract(path):
    site, = (ast.literal_eval(node.value) for node in ast.parse(path.read_bytes()).body
             if isinstance(node, ast.Assign) and len(node.targets) == 1
             and isinstance(node.targets[0], ast.Name) and node.targets[0].id == "SITE")
    names = {"_need", "_ip", "_number", "_field", "front", "_snapshot", "preselect"}
    defs = [node for node in ast.parse(site).body
            if isinstance(node, ast.FunctionDef) and node.name in names]
    if len(defs) != len(names) or {node.name for node in defs} != names:
        raise ValueError("unexpected selection functions")
    return compile(ast.Module(body=defs, type_ignores=[]), "checked_site", "exec")


class PreselectTest(unittest.TestCase):
    functions = None

    def choose(self, obs, strict_ns=0):
        if self.functions is None:
            self.skipTest("supply the generated window.py")

        def sleep(seconds):
            self.assertGreaterEqual(seconds, 0)
            self.assertLessEqual(seconds, .1)
            obs.clock += round(seconds * NS)

        scope = dict(re=re, IPv4Address=IPv4Address, address=f.VIP, PROXY=f.PID, NS=NS,
                     now=lambda: obs.clock, time=SimpleNamespace(sleep=sleep),
                     raw_front=obs.raw, require_active=obs.active)
        exec(self.functions, scope)
        parse = scope["front"]
        strict = []

        def confirm(raw, address, pid):
            strict.append(obs.reads)
            obs.clock += strict_ns
            return parse(raw, address, pid)

        scope["front"] = confirm
        history = scope["preselect"](f.GO)
        self.assertEqual(strict, [obs.reads])
        self.assertEqual(len(history), obs.reads)
        return history

    def test_first_complete_snapshot(self):
        for peers in ((), (f.OK,), (f.OK, f.other(f.OK))):
            with self.subTest(peers=len(peers)):
                obs = f.Observation(f.view(*peers), f.view(), read_ns=123)
                self.assertEqual(self.choose(obs), [[123, len(peers), 0]])

    def test_pending_beyond_two_seconds(self):
        obs = f.Observation(*([f.view(f.RECEIVED)] * 8 + [f.view(f.OK)]), read_ns=250_000_000)
        rows = self.choose(obs)
        self.assertGreater(rows[-1][0], 2 * NS)
        self.assertEqual([r[1:] for r in rows], [[1, 1]] * 8 + [[1, 0]])

    def test_change_before_arm_is_sampled_afresh(self):
        obs = f.Observation(f.view(f.NEW), f.view(f.RECEIVED, f.other(f.OK)),
                            f.view(f.other(f.OK)), read_ns=10)
        self.assertEqual([r[1:] for r in self.choose(obs)], [[1, 1], [2, 1], [1, 0]])

    def test_revocation_during_read(self):
        obs = f.Observation(f.view(f.OK), revoked=True)
        with self.assertRaises(RuntimeError):
            self.choose(obs)
        self.assertEqual(obs.reads, 1)

    def test_invalid_is_terminal(self):
        for row in (f.RECEIVED + " bytes_sent:25", f.RECEIVED + " bytes_acked:25",
                    f.RECEIVED + " bytes_received:283", f.OK + " bytes_sent:25",
                    f.OK.replace("acked:25", "acked:0"), f.NEW.replace("pid=1234", "pid=1235")):
            obs = f.Observation(f.view(row), f.view(f.OK))
            with self.subTest(row=row):
                with self.assertRaises(f.REJECTED):
                    self.choose(obs)
                self.assertEqual(obs.reads, 1)

    def test_both_deadlines_include_read_and_strict_parse(self):
        for age, remaining in ((0, 8 * NS), (12 * NS, NS)):
            with self.subTest(age=age):
                self.choose(f.Observation(f.view(f.OK), age=age, read_ns=remaining - 1))
                with self.assertRaises(f.REJECTED):
                    self.choose(f.Observation(f.view(f.OK), age=age, read_ns=remaining))
                with self.assertRaises(f.REJECTED):
                    self.choose(f.Observation(f.view(f.OK), age=age, read_ns=remaining - 1),
                                strict_ns=1)

    def test_expired_plan_no_read(self):
        obs = f.Observation(f.view(f.OK), age=13 * NS)
        with self.assertRaises(f.REJECTED):
            self.choose(obs)
        self.assertEqual(obs.reads, 0)

    def test_last_allowed_read(self):
        obs = f.Observation(*([f.view(f.NEW)] * 31 + [f.view()]), read_ns=1)
        self.assertEqual(self.choose(obs)[-1][1:], [0, 0])
        self.assertEqual(obs.reads, 32)

    def test_no_33rd_read(self):
        obs = f.Observation(*([f.view(f.RECEIVED)] * 32 + [f.view(f.OK)]), read_ns=1)
        with self.assertRaises(f.REJECTED):
            self.choose(obs)
        self.assertEqual(obs.reads, 32)


if __name__ == "__main__":
    PreselectTest.functions = extract(Path(sys.argv.pop(1)))
    unittest.main()
