# SPDX-License-Identifier: MIT
"""CPU fixtures only. No sampler, worker process or driver is started."""
import ast
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238.owner265 import adapt


ROOT = os.getenv("CLEAR247_SCALE") or os.getenv("WINDOW238_ARCHIVE")
TRACE = '''class _Trace:
    def observe(self, action, lo, hi, cards, sm, worker=None):
        mode = self.mode
        try:
            self._validate()
        except RuntimeError as exc:
            if exc.args == ("thermal",):
                card = cards[exc.details["gpu"]]
                exc.details.update(temp_c=card[1], thermal_flags=card[2])
            exc.checked_phase = mode
            raise
'''
LIMITS = "_LIMITS.update(temp_c=2**32-1, thermal_flags=96)\n"
FAULT = (Path(__file__).resolve().parent.parent / "live19/first_fault.py").read_text()
FAULT = FAULT.replace("_LIMITS.update(dict.fromkeys", LIMITS + "_LIMITS.update(dict.fromkeys")
RANKS = (101, 102, 103, 104)
HI = 987654321


def fixture(board, fault):
    board, fault = adapt(board, fault)
    # Copy only the pure validation methods. No guest imports or constructors.
    ns = {}
    nodes = []
    for node in ast.parse(board).body:
        if isinstance(node, ast.FunctionDef) and node.name in ("_fault", "_need", "observe_ranks"):
            nodes.append(node)
        if isinstance(node, ast.ClassDef) and node.name in ("_Trace", "_Worker"):
            node.body = [f for f in node.body if isinstance(f, ast.FunctionDef)
                         and f.name in ("observe", "_validate")]
            nodes.append(node)
    exec(compile(ast.Module(nodes, []), "<sample>", "exec", optimize=0), ns)
    # The archive has the same local recorder except for a comment.
    _, local = adapt(TRACE, FAULT)
    if ast.dump(ast.parse(fault)) != ast.dump(ast.parse(local)):
        raise ValueError("unexpected first fault recorder")
    exec(compile(local, "<recorder>", "exec", optimize=0), ns)
    tr = ns["_Trace"]()
    tr.mode, tr.stock, tr.ranks = "trial", 99, RANKS
    tr.timing = lambda lo, hi: None
    tr.data = dict(peak=[0]*4, min_free=[2**64]*4)
    return tr, SimpleNamespace(**ns)


def sample(owners):
    return [(8192, 60, 0, tuple(owners) if not i else (rank,), 100, 50)
            for i, rank in enumerate(RANKS)]


class Adapter(unittest.TestCase):
    def test_strict_transformation(self):
        board, fault = adapt(TRACE, FAULT)
        for args in ((board, FAULT), (TRACE, fault), (TRACE*2, FAULT), (TRACE, FAULT*2),
                     ("", FAULT), (TRACE, ""), (None, FAULT)):
            with self.assertRaises(ValueError):
                adapt(*args)
        for args in ((TRACE + "(", FAULT), (TRACE, FAULT + "(")):
            with self.assertRaises(SyntaxError):
                adapt(*args)

    def test_preserve_original_exception(self):
        tr, _ = fixture(TRACE, FAULT)
        problem = RuntimeError("compute owner")
        problem.details = {"gpu": 0}
        def fail():
            raise problem
        tr._validate = fail
        with self.assertRaises(RuntimeError) as caught:
            tr.observe("sample", 1, HI, [], 1)
        self.assertIs(caught.exception, problem)
        self.assertEqual(problem.details, {"gpu": 0})
        self.assertEqual(problem.checked_phase, "trial")

    def test_recorder_limits_and_private_fields(self):
        _, ns = fixture(TRACE, FAULT)
        r = ns.FirstFault()
        r.record("compute owner", "trial", pid=111, owners=[211], owner_hi_ns=2**63,
                 owner_total=13, owner_rank=True, owner_peer=-1, owner_stock="1",
                 worker_seen=2, worker_retiring=False, owner_worker=12)
        with self.assertRaises(ns.Fault) as caught:
            r.check()
        self.assertEqual(caught.exception.mismatch["first"],
                         dict(code="compute owner", phase="trial", owner_worker=12))


@unittest.skipUnless(ROOT, "provide local SCALE26 archive")
class Archived(unittest.TestCase):
    def test_actual_rank_checks(self):
        for name in ("b48", "b50", "a42"):
            source = Path(ROOT) / name / "release"
            tr, ns = fixture((source / "board.py").read_text(), (source / "first_fault.py").read_text())
            w = ns._Worker()
            w.trial = SimpleNamespace(parent=SimpleNamespace(pid=201))
            w.state = dict(pid=301, observed=3, absent=False, released=False, retire_ns=None)
            for owners, code, counts in (
                ((101,), "compute owner", (1, 0, 0, 0)),
                ((301,), "compute owner", (0, 1, 0, 0)),
                ((101, 101), "compute owner", (2, 0, 0, 0)),
                ((101, 102), "foreign or returned compute context", (1, 0, 1, 0)),
                ((99, 101), "foreign or returned compute context", (1, 0, 0, 1)),
                ((101, 401), "foreign or returned compute context", (1, 0, 0, 0)),
            ):
                with self.subTest(template=name, owners=owners):
                    with self.assertRaises(RuntimeError) as caught:
                        tr.observe("sample", HI-1, HI, sample(owners), 100, (w,))
                    exc = caught.exception
                    self.assertEqual(exc.args, (code,))
                    self.assertEqual(exc.checked_phase, "trial")
                    rec = ns.FirstFault()
                    rec.record(exc, exc.checked_phase, **exc.details)
                    with self.assertRaises(ns.Fault) as recorded:
                        rec.check()
                    rank, worker, peer, stock = counts
                    self.assertEqual(recorded.exception.mismatch["first"],
                                     dict(code=code, phase="trial", gpu=0, owner_hi_ns=HI,
                                          owner_total=len(owners), owner_rank=rank, owner_peer=peer,
                                          owner_worker=worker, owner_stock=stock, worker_seen=1,
                                          worker_retiring=0))
            # A fault on the last card must use its own worker snapshot.
            workers = tuple(SimpleNamespace(trial=SimpleNamespace(parent=SimpleNamespace(pid=201+i)),
                                            state=dict(pid=301+i, observed=3, retire_ns=HI-2 if i == 3 else None))
                            for i in range(4))
            cards = sample([101])
            cards[3] = (8192, 60, 0, (304,), 100, 50)
            with self.assertRaisesRegex(RuntimeError, "compute owner") as caught:
                tr.observe("sample", HI-1, HI, cards, 100, workers)
            d = caught.exception.details
            self.assertEqual((d["gpu"], d["owner_worker"], d["owner_rank"], d["worker_retiring"]),
                             (3, 1, 0, 1))
            tr.mode = "stock"
            with self.assertRaisesRegex(RuntimeError, "stock context missing") as caught:
                tr.observe("sample", HI-1, HI, sample([101]), 100)
            self.assertEqual(caught.exception.details["worker_seen"], 0)
            hot = sample([101, 99])
            hot[0] = (8192, 93, 0, (), 100, 50)
            with self.assertRaisesRegex(RuntimeError, "thermal") as caught:
                tr.observe("sample", HI-1, HI, hot, 100)
            self.assertEqual(caught.exception.details, dict(gpu=0, temp_c=93, thermal_flags=0))


if __name__ == "__main__":
    unittest.main()
