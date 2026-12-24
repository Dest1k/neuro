# SPDX-License-Identifier: MIT
"""Deterministic CPU checks for rank snapshots and the WAKEBOUND319 call boundary."""
from hashlib import sha256
import os
from pathlib import Path, PurePath
from struct import pack
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238.advance import advance
from tools.experiments.gb202.window238.fragments import fragments
from tools.experiments.gb202.window238.rank_pass325 import RANKS, RankPass
from tools.experiments.gb202.window238.test_advance290 import parser

OLD = b"NPROG1 9 10 1000\n"
ONE = OLD + b"NPROG1 10 10 0\n"
APPEND = b"NPROG1 11 10 0\n"
TWO = ONE + APPEND
PATHS = {k: PurePath("one", k, "output") for k in RANKS}
PIN = "abdff9feb7acb5e41acfc5651317d60149b462cbd2c30c436f0a3cbf1533aece"


class RankChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.parse = staticmethod(parser(Path(__file__).resolve().parents[3]))

    def setUp(self):
        self.raw = dict.fromkeys(PATHS.values(), TWO)
        self.read = Mock(side_effect=self.raw.__getitem__)
        self.probe = RankPass(PATHS, 10, self.parse, self.read)

    def test_all_byte_cuts_with_real_parser(self):
        for rank, path in PATHS.items():
            for n in range(len(APPEND)):
                self.raw[path] = ONE + APPEND[:n]
                probe = RankPass(PATHS, 10, self.parse, self.read)
                self.assertIs(probe(), False)
                self.assertEqual(probe.stalled(), rank)
                self.raw[path] = TWO
                self.assertIs(probe(), True)
                with self.assertRaises(ValueError):
                    probe.stalled()
        self.assertEqual(self.read.call_count, 4 * len(APPEND) * 2 * len(RANKS))

    def test_byte_at_a_time_and_exact_reuse(self):
        previous = None
        for n in range(len(TWO) + 1):
            raw = TWO[:n]
            previous = fragments(advance, self.parse, previous, raw, 10)
            saved, state = previous
            self.assertEqual(saved, raw)
            closed = raw[:raw.rfind(b"\n") + 1]
            self.assertEqual(state, advance(self.parse, None, closed, 10))
            if raw.endswith(b"\n"):
                self.assertIs(state[0], raw)
        self.assertEqual(state[4], 2)

    def test_preserve_partial_prefix_and_rank_changes(self):
        self.raw[PATHS["1"]] = ONE
        self.raw[PATHS["3"]] += b"NPROG1 12 "
        self.assertIs(self.probe(), False)
        self.assertEqual(self.probe.stalled(), "1")
        self.raw[PATHS["1"]] = TWO
        self.assertIs(self.probe(), False)
        self.assertEqual(self.probe.stalled(), "3")
        # A newly stalled first rank must not hide a changed later prefix.
        self.raw[PATHS["0"]] += b"NPRO"
        self.raw[PATHS["3"]] = TWO + b"NPROG1 13 10 0\n"
        with self.assertRaises(ValueError):
            self.probe()
        self.assertEqual(self.read.call_count, 12)
        with self.assertRaises(ValueError):
            self.probe.stalled()
        with self.assertRaises(ValueError):
            self.probe()

    def test_bad_prefix_or_edge_rejected_before_parse(self):
        cut = ONE + b"NPROG1 11 "
        prev = fragments(advance, self.parse, None, cut, 10)
        for previous, value, edge in ((prev, ONE, 10), (prev, TWO, 12),
                                      (prev, ONE + b"NPROG1 12 10 0\n", 10),
                                      ((cut, (b"", 10, None, None, 0)), TWO, 10),
                                      (None, ONE[:-1] + b"\r" + APPEND, 10)):
            with self.assertRaises(ValueError):
                fragments(self.fail, self.parse, previous, value, edge)

    def test_invalid_closed_row_still_fails(self):
        for suffix in (b"NPROG1 11 \n", b"NPROG1 10 10 0\n", b"NPROG1 11 9 0\n"):
            self.raw[PATHS["0"]] = ONE + suffix
            with self.assertRaises(ValueError):
                RankPass(PATHS, 10, self.parse, self.read)()

    def test_rank_binding(self):
        for bad in (dict(reversed(list(PATHS.items()))), dict(list(PATHS.items())[:3]),
                    {**PATHS, "1": PATHS["0"]}, {**PATHS, "2": PurePath("two/2/output")}):
            with self.assertRaises(ValueError):
                RankPass(bad, 10, self.parse, self.read)

    @unittest.skipUnless("WINDOW238_WAKE319" in os.environ, "separate research branch")
    def test_isolated_wakebound_boundary(self):
        # Load the exact prototype as published. No system descriptor or clock access.
        src = Path(os.environ["WINDOW238_WAKE319"]).read_bytes()
        self.assertEqual(sha256(src).hexdigest(), PIN)
        ns = {"__name__": __name__}
        exec(compile(src, "<wakebound319>", "exec"), ns)
        now = [0]
        calls = []
        obs = SimpleNamespace(tails={7: ("2", None)}, ready=set(), pending={})
        self.raw[PATHS["2"]] = ONE + b"NPROG1 11 "

        def selected(fds, *_):
            self.assertEqual(fds, [7])
            calls.append("select")
            now[0] += 1_000_000
            return [7], [], []

        def notice(fd, length):
            self.assertEqual((fd, length), (7, 65536))
            calls.append("read")
            return pack("=iIII", 1, 2, 0, 0)

        def sleep(duration):
            now[0] += round(duration * 1e9)

        def run(fn):
            return ns["run_window"](ns["WakeWindow"](5_000_000), obs, self.probe.stalled, fn,
                                    ready=lambda: True, current=lambda: True, stop=lambda: False,
                                    revoked=lambda: False, clock=lambda: now[0], select_fn=selected,
                                    read_fn=notice, sleep_fn=sleep)

        # A direct triple is truthy even when its first field is False.
        self.assertEqual(run(lambda: (False, PATHS["2"], {}))["status"], "ready")
        self.assertEqual(calls, [])
        result = run(self.probe)
        self.assertEqual(result["passes"], ["stalled", "stalled"])
        self.assertEqual(self.read.call_count, 8)
        self.assertEqual((calls, now), (["select", "read"], [5_000_000]))
        self.raw[PATHS["2"]] = TWO
        self.assertIs(self.probe(), True)
