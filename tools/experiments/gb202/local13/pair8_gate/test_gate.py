"""Exercise the final pre-commit gate with synthetic peers and an inert commit."""
import ast
from pathlib import Path
import sys
import traceback
from types import SimpleNamespace
import unittest


def extract(path):
    outer = ast.parse(path.read_bytes())
    site, = (ast.literal_eval(node.value) for node in outer.body
             if isinstance(node, ast.Assign) and len(node.targets) == 1
             and getattr(node.targets[0], "id", None) == "SITE")
    gate, = (fn for fn in ast.parse(site).body
             if isinstance(fn, ast.FunctionDef) and fn.name == "cut_and_drain")
    program = compile(ast.Module(body=[gate], type_ignores=[]), "checked_site", "exec")
    # Public fixtures contain only two assignments. In the operator bundle
    # exercise the actual fault recorder without running the module or supervisor.
    if len(outer.body) == 2 and all(isinstance(node, ast.Assign) for node in outer.body):
        marker, = outer.body[0].targets
        assert marker.id == "FIXTURE" and ast.literal_eval(outer.body[0].value) is True
        return site.splitlines(), program, None
    block = ast.parse("try:\n cut_and_drain({}, 'scope', 0)\nexcept Exception:\n pass")
    block.body[0].handlers = outer.body[-1].body[-1].handlers
    return site.splitlines(), program, compile(block, "unit", "exec")


class ReachedCommit(Exception):
    pass


class GateTest(unittest.TestCase):
    peers = {("192.0.2.1", 44000): (32, "5c")}

    def exercise(self, live, delta, event, calls, expected=None):
        steps, records = [], []

        def count():
            steps.append("count")
            return 17 if len(steps) == 1 else 17 + delta

        def watch(ms):
            steps.append(("watch", ms))
            return [[3, 4]] if event else []

        def second(reference=None):
            steps.append("second")
            return live

        def commit(n):
            steps.append(("commit", n))
            raise ReachedCommit

        watcher = SimpleNamespace(count=count, watch=watch, close=lambda: steps.append("close"))
        env = dict(Admission=lambda: watcher, eligible_front=lambda *args: self.peers.copy(),
                   direct=lambda: None, rules=lambda *args: {}, ncheck=lambda *args: None,
                   collector=lambda plan: "scope", ac=SimpleNamespace(status=lambda: {"unknown": []}),
                   connections=second, commit=commit, now=lambda: 1, action="watch",
                   record=lambda name, row: records.append((name, row)), __file__="unit")
        exec(program, env)
        if expected is None:
            with self.assertRaises(ReachedCommit):
                env["cut_and_drain"]({}, "scope", 0)
        elif handler is None:
            try:
                env["cut_and_drain"]({}, "scope", 0)
            except AssertionError as exc:
                line, = (n for frame, n in traceback.walk_tb(exc.__traceback__)
                         if frame.f_code.co_name == "cut_and_drain")
            else:
                self.fail("missing refusal")
        else:
            with self.assertRaises(SystemExit) as caught:
                exec(handler, env)
            self.assertEqual(caught.exception.code, 1)
            (name, row), = records
            self.assertEqual((name, row["reason"]), ("fault", "AssertionError"))
            self.assertEqual(set(row), {"at", "reason", "places"})
            function, line = row["places"][-1]
            self.assertEqual(function, "cut_and_drain")
        if expected is not None:
            statement = ast.parse(lines[line - 1].strip())
            self.assertEqual(ast.dump(statement), ast.dump(ast.parse("assert " + expected)))
        self.assertEqual(steps, ["count", "second", *calls, "close"])

    def test_disappearance_stops_before_count(self):
        self.exercise({}, 1, True, [], "prior == live")

    def test_replacement_stops_before_count(self):
        self.exercise({("192.0.2.1", 44000): (32, "5d")}, 0, False, [], "prior == live")

    def test_count_change_stops_before_poll(self):
        self.exercise(self.peers, 1, True, ["count"], "watcher.count() == count")

    def test_event_despite_equal_count(self):
        self.exercise(self.peers, 0, True, ["count", ("watch", 0)], "not watcher.watch(0)")

    def test_stable_reaches_single_commit(self):
        self.exercise(self.peers, 0, False, ["count", ("watch", 0), ("commit", 1)])


if __name__ == "__main__":
    assert __debug__ and sys.flags.isolated and sys.flags.dont_write_bytecode
    lines, program, handler = extract(Path(sys.argv.pop(1)))
    unittest.main()
