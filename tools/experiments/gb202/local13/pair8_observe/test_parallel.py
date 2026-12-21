"""Offline tests. Pass the generated window.py as the first argument."""
import ast
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
from threading import Barrier
import unittest
from unittest.mock import Mock


def extract(path):
    module = ast.parse(path.read_bytes())
    site, = (ast.literal_eval(node.value) for node in module.body
             if isinstance(node, ast.Assign) and len(node.targets) == 1
             and isinstance(node.targets[0], ast.Name) and node.targets[0].id == "SITE")
    names = {"observe_pairs48", "paired_window48"}
    defs = [node for node in ast.parse(site).body
            if isinstance(node, ast.FunctionDef) and node.name in names]
    if len(defs) != 2 or {node.name for node in defs} != names:
        raise ValueError("unexpected observation functions")
    return compile(ast.Module(body=defs, type_ignores=[]), "observation", "exec")


class Table:
    def __init__(self, read, name=""):
        self.read = read
        self.name = name

    def __truediv__(self, part):
        return Table(self.read, self.name + "/" + str(part))

    def read_text(self):
        return self.read(self.name)


class ParallelTests(unittest.TestCase):
    functions = None

    def setUp(self):
        if self.functions is None:
            self.skipTest("supply the generated window.py")
        self.scope = {"ThreadPoolExecutor": ThreadPoolExecutor}
        exec(self.functions, self.scope)
        self.window = self.scope["paired_window48"]

    def observe(self, fail=None):
        barrier = Barrier(2, timeout=2)
        completed = []
        snapshots = {False: iter(({1, 2}, {2, 3})), True: iter(({4, 5}, {5, 6}))}
        scans = []

        def owners(root, groups, names, proxy):
            self.assertIs(root, proc)
            self.assertEqual(groups, "groups")
            self.assertEqual(names, ["proxy"] if proxy else ["reader"])
            scans.append((proxy, len(completed)))
            return next(snapshots[proxy])

        def read(name):
            self.assertEqual(len(scans), 2)
            barrier.wait()
            completed.append(name)
            if name == fail:
                raise OSError("table unavailable")
            return name

        proc = Table(read)
        self.match = Mock(return_value="paired")
        self.scope.update(service_inodes48=owners, socket_pairs48=self.match)
        result = self.scope["observe_pairs48"](
            proc, "groups", 7, "local", "container", ["reader"], "proxy")
        self.assertEqual(scans, [(False, 0), (True, 0), (False, 2), (True, 2)])
        self.match.assert_called_once_with("/net/tcp", "/7/net/tcp", "local", "container", {2}, {5})
        return result

    def test_overlap_and_owner_intersections(self):
        self.assertEqual(self.observe(), "paired")

    def test_failure_on_either_side(self):
        for side in ("/net/tcp", "/7/net/tcp"):
            with self.subTest(side=side):
                with self.assertRaisesRegex(OSError, "table unavailable"):
                    self.observe(side)
                self.match.assert_not_called()

    def test_miss_resets_streak(self):
        states = ["paired", "sender", "paired", "paired"]
        ok, history = self.window(iter(states).__next__, lambda: 0)
        self.assertTrue(ok)
        self.assertEqual(history, [(s, 0) for s in states])

    def test_no_ninth_sample(self):
        sample = Mock(side_effect=["unmatched"] * 7 + ["paired", "paired"])
        ok, history = self.window(sample, lambda: 0)
        self.assertFalse(ok)
        self.assertEqual((sample.call_count, len(history)), (8, 8))

    def test_deadline_on_completion(self):
        for elapsed, expected in ((249_999_999, True), (250_000_000, False)):
            with self.subTest(elapsed=elapsed):
                clock = iter([0, 0, 1, 1, elapsed])
                ok, history = self.window(lambda: "paired", clock.__next__)
                self.assertIs(ok, expected)
                self.assertEqual(history[-1], ("paired", elapsed))

    def test_no_start_at_deadline(self):
        sample = Mock(return_value="paired")
        self.assertEqual(self.window(sample, iter([0, 250_000_000]).__next__), (False, []))
        sample.assert_not_called()


if __name__ == "__main__":
    ParallelTests.functions = extract(Path(sys.argv.pop(1)))
    unittest.main()
