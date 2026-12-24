# SPDX-License-Identifier: MIT
"""Reproduce the archived rejection and exercise both real Monitor constructors offline."""
import ast
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import site252
from test_assemble252 import templates, sizes
from test_site252 import ROOTS, SCALE, synthetic


def ranks(job):
    node, = (n for n in ast.parse(job).body if isinstance(n, ast.Assign)
             and getattr(n.targets[0], "id", None) == "RANKS19")
    return ast.literal_eval(node.value)


def instantiate(files, stock, owners, *, stale=False, diagnostics=False):
    # Load only the two pinned support modules and the pinned/rebound board
    # in an isolated interpreter. No sampler, worker, NVML or model calls.
    program = """
import ctypes, sys, threading
def unexpected(*args, **kw):
    raise AssertionError('monitor construction touched a driver or started a thread')
threading.Thread.start = ctypes.CDLL = unexpected
sys.path.insert(0, sys.argv[1])
from board import Monitor
stock, *ranks = map(int, sys.argv[2:])
monitor = Monitor(stock, ranks)
assert monitor._trace.stock == stock and monitor._trace.ranks == tuple(ranks)
assert monitor._trace.mode == 'stock' and not monitor._thread.is_alive()
"""
    with tempfile.TemporaryDirectory() as tmp:
        for name, pin in (("first_fault.py", "09dd34225aa523f48f71cdd6048d17310617bfaddf39d8ccf8d6d1a841e39aeb"),
                          ("retirement.py", "da68e90d5ed742b61ae4a7ae3aae6a7899557bae239e057a2dc87d9331683a21")):
            data = files["release/" + name]
            if diagnostics and name == "first_fault.py":
                pin = "7f4135248ae7ce742886981b333790f1019e3402ffdc472e469de9287ab74274"
            if sha256(data).hexdigest() != pin:
                raise ValueError("unexpected monitor dependency")
            (Path(tmp) / name).write_bytes(data)
        (Path(tmp) / "board.py").write_bytes(files["release/board.py"])
        result = subprocess.run([sys.executable, "-IBS", "-c", program, tmp, str(stock), *map(str, owners)],
                                capture_output=True, timeout=5)
        if stale:
            if not result.returncode or not result.stderr.rstrip().endswith(b"RuntimeError: stock binding"):
                raise AssertionError("missed original B49 failure")
        elif result.returncode:
            raise AssertionError("constructor rejected newly bound configuration")


class Required(unittest.TestCase):
    def test_partial_job_is_not_a_release(self):
        origin, b, _, first, _ = synthetic()
        for change in ({}, {"release/board.py": "pass"}):
            with self.assertRaises(ValueError):
                site252.rebind(first | change, b, origin=origin)


@unittest.skipUnless(SCALE and all(ROOTS.values()), "provide pinned W32 templates")
class Board(unittest.TestCase):
    def test_monitor_on_each_leg(self):
        for leg, cfg, files, _ in templates(check_builder=True):
            original = Path(ROOTS["ARCHIVE"]) / ("b48" if leg == "B" else "a42") / "release"
            board = files["release/board.py"].decode()
            original_board = (original / "board.py").read_text()
            job = files["release/job.py"].decode()
            stock, owners = cfg["stock"], ranks(job)
            prior = site252._literal((original / "job.py").read_text(), "expected")["stock"]
            self.assertNotEqual(prior, stock)
            self.assertEqual(original_board.replace(f"stock_pid == {prior},", f"stock_pid == {stock},"), board)
            instantiate(files, stock, owners)
            if leg == "B":
                instantiate(files | {"release/board.py": original_board.encode()}, stock, owners, stale=True)
            ctor = site252._trace_class(board)
            with self.assertRaisesRegex(RuntimeError, "stock binding"):
                ctor(prior, owners)
            with self.assertRaisesRegex(RuntimeError, "rank binding"):
                ctor(stock, owners[::-1])
            self.assertLess(max(sizes(cfg, files)), 60000)

    def test_order_and_bad_pids(self):
        original = Path(ROOTS["ARCHIVE"]) / "b48/release"
        job, board = [(original / n).read_text() for n in ("job.py", "board.py")]
        old = ranks(job)
        stock = site252._literal(job, "expected")["stock"]
        def replace(owners):
            needle = next(line for line in job.splitlines() if line.startswith("RANKS19="))
            return job.replace(needle, f"RANKS19={owners!r}")
        updated = site252._monitor(board, replace(old[::-1]), "B")
        trace = site252._trace_class(updated)(stock, old[::-1])
        self.assertEqual(trace.ranks, tuple(old[::-1]))
        for bad in (old[:3], [stock, *old[1:]], [old[1], *old[1:]], [True, *old[1:]]):
            with self.assertRaises(ValueError):
                site252._monitor(board, replace(bad), "B")
        for bad in (board + "\n", board.replace("stock binding", "stale binding")):
            with self.assertRaises(ValueError):
                site252._monitor(bad, job, "B")
