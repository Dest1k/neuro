# SPDX-License-Identifier: MIT
"""CHAIN642 counterexample against the pinned public Probe implementation."""
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
import unittest

REPO = Path(__file__).resolve().parents[3]
PIN = "1ada3631d086a4769ba93995903e0c5103e4f20c"
PROBE_SHA = "5fe6a8bebeafa620893578dccab3de0c3937e885763942cad332543c3bc3a25d"
PROBE_PATH = "tools/experiments/gb202/decode359/probe359.py"


class Chain642Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = subprocess.check_output(["git", "-C", str(REPO), "show", f"{PIN}:{PROBE_PATH}"])
        if sha256(source).hexdigest() != PROBE_SHA:
            raise RuntimeError("unexpected pinned Probe source")
        cls.probe = type(sys)("chain642_pinned_probe")
        exec(compile(source, "pinned-probe359.py", "exec"), vars(cls.probe))

    def setUp(self):
        m = self.probe
        now = 10_000_000_000
        self.now = now
        self.plan = m.Plan("op", 1, "engine", ("rid",), 4,
                           now - 1_000_000_000, now + 1_000_000_000,
                           5_000_000, 50_000_000, 50_000_000, 1_000_000_000)
        self.gateway = m.Gateway(now, now + 10_000_000, 1, ("rid",), True, True)
        self.engine = m.Engine(now, now + 10_000_000, "engine", 1, 0, 0, 0,
                               1, 1, False, 0, True)
        self.safety = m.Safety(now, now + 10_000_000, "op", True, True,
                               now + 5_000_000)

    def stream(self, first, last):
        return self.probe.Stream(
            self.now, self.now + 10_000_000, "rid",
            self.now - 100_000_000, self.now - 90_000_000,
            first, last, 1_000_000, self.now + 10_000_000, True)

    def decide(self, first, last):
        snapshot = self.probe.Snapshot(self.gateway, self.engine, self.safety,
                                       (self.stream(first, last),))
        return self.probe.Probe(self.plan).decide(self.now, snapshot)

    def test_zero_first_last_force_hold_despite_valid_protections(self):
        result = self.decide(0, 0)
        self.assertEqual(result.duty, (0, 0, 0, 0))
        self.assertEqual(result.reason, "unconfirmed-stream")

    def test_real_first_last_accept_same_otherwise_valid_snapshot(self):
        result = self.decide(self.now - 80_000_000, self.now - 1_000_000)
        self.assertEqual(result.duty, (1, 1, 1, 1))
        self.assertEqual(result.reason, "decode")

    def test_probe_instance_is_single_use(self):
        first = self.decide(self.now - 80_000_000, self.now - 1_000_000)
        self.assertEqual(first.duty, (1, 1, 1, 1))
        second = self.probe.Probe(self.plan).decide(
            self.now, self.probe.Snapshot(self.gateway, self.engine, self.safety,
                                         (self.stream(self.now - 80_000_000,
                                                      self.now - 1_000_000),)))
        self.assertEqual(second.duty, (1, 1, 1, 1))
        probe = self.probe.Probe(self.plan)
        snapshot = self.probe.Snapshot(self.gateway, self.engine, self.safety,
                                       (self.stream(self.now - 80_000_000,
                                                    self.now - 1_000_000),))
        self.assertEqual(probe.decide(self.now, snapshot).duty, (1, 1, 1, 1))
        self.assertEqual(probe.decide(self.now, snapshot).reason, "spent")


if __name__ == "__main__":
    unittest.main()
