"""Simulate both internal checks with the actual SITE functions and synthetic clocks."""
import ast
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest


DATA = json.loads(Path(__file__).with_name("readings.json").read_bytes())
REFUSAL = DATA["refusal"]
PASS = DATA["passive"][0][-1]
EDGE = [["paired", 100_000_000], ["paired", 250_000_000]]
INSIDE = [["paired", 100_000_000], ["paired", 249_999_999]]


def extract(path):
    site, = (ast.literal_eval(node.value) for node in ast.parse(path.read_bytes()).body
             if isinstance(node, ast.Assign) and len(node.targets) == 1
             and getattr(node.targets[0], "id", None) == "SITE")
    names = {"paired_window48", "direct", "cut_and_drain"}
    functions = [node for node in ast.parse(site).body
                 if isinstance(node, ast.FunctionDef) and node.name in names]
    if len(functions) != 3 or {fn.name for fn in functions} != names:
        raise ValueError("unexpected boundary functions")
    return compile(ast.Module(body=functions, type_ignores=[]), "checked_site", "exec")


class Boundaries(unittest.TestCase):
    functions = None
    before = ["front", "direct"]
    after = before + ["syntax", "commit", "install", "cut", "delivery", "idle", "direct"]

    def exercise(self, histories, refusal=None):
        if self.functions is None:
            self.skipTest("supply the generated window.py")
        steps = []
        checks = iter(histories)
        clock = 0

        def sample():
            nonlocal clock
            status, elapsed = next(rows)
            clock = origin + elapsed
            return status

        def direct():
            nonlocal rows, origin
            steps.append("direct")
            origin = clock
            rows = iter(next(checks))
            try:
                actual_direct()
            finally:
                self.assertIsNone(next(rows, None), "stopped observation early")

        def initial(*args):
            steps.append("front")
            return {"peer": 1}

        def commit(count):
            self.assertEqual(count, 1)
            steps.append("commit")
            return clock

        def delivery(*args):
            steps.append("delivery")
            return {}

        rows, origin = None, None
        watcher = SimpleNamespace(count=lambda: 0, watch=lambda ms: False,
                                  close=lambda: steps.append("close"))
        idle = dict(complete=True, unknown=0, clients=0, active=0, queued=0,
                    frozen=0, paused=False, busy=False)
        env = dict(NS=10**9, time=SimpleNamespace(monotonic_ns=lambda: clock),
                   now=lambda: clock, Admission=lambda: watcher, sample48=sample,
                   eligible_front=initial, rules=lambda *args: {}, commit=commit,
                   ncheck=lambda config, check=False: steps.append("syntax" if check else "install"),
                   collector=lambda plan: "reader", ac=SimpleNamespace(status=lambda: idle),
                   connections=lambda reference=None: {} if "commit" in steps else {"peer": 1},
                   record=lambda name, data: steps.append(name), require_active=lambda: None,
                   text=lambda *args: "", address="fixture", PROXY=1, during=delivery,
                   tcp28=lambda: True, demand=lambda: idle, clear26=lambda state: steps.append("idle"),
                   stock=lambda: True, generations=lambda state: [1, 2])
        exec(self.functions, env)
        actual_direct, env["direct"] = env["direct"], direct
        if refusal is None:
            self.assertEqual(env["cut_and_drain"]({}, "reader", 0), histories[0][-1][1])
            self.assertEqual(steps, self.after + ["drained", "close"])
        else:
            with self.assertRaises(AssertionError) as caught:
                env["cut_and_drain"]({}, "reader", 0)
            self.assertEqual(caught.exception.pair_history, list(map(tuple, refusal)))
            self.assertEqual(steps, (self.before if len(histories) == 1 else self.after) + ["close"])
        self.assertIsNone(next(checks, None), "missing internal observation")

    def test_recorded_failure_prevents_commit(self):
        self.exercise([REFUSAL], REFUSAL)

    def test_recorded_failure_after_delivery_prevents_drained(self):
        self.exercise([PASS, REFUSAL], REFUSAL)

    def test_limit_is_strict_before_commit(self):
        self.exercise([EDGE], EDGE)

    def test_limit_is_strict_after_delivery(self):
        self.exercise([PASS, EDGE], EDGE)

    def test_two_independent_observations_inside_limit(self):
        self.exercise([INSIDE, INSIDE])

    def test_one_match_cannot_continue_the_previous_streak(self):
        fresh = [["paired", 10_000_000]] + [["sender", n * 10_000_000] for n in range(2, 9)]
        self.exercise([PASS, fresh], fresh)


if __name__ == "__main__":
    assert __debug__ and sys.flags.isolated and sys.flags.dont_write_bytecode
    Boundaries.functions = extract(Path(sys.argv.pop(1)))
    unittest.main()
