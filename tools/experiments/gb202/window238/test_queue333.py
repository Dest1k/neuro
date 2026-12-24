# SPDX-License-Identifier: MIT
"""QUEUE333: local inotify on private files, synthetic records and decision clock."""
from hashlib import sha256
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import time
from types import ModuleType
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238.rank_pass325 import RANKS, RankPass
from tools.experiments.gb202.window238.test_advance290 import parser

ROOT = Path(__file__).resolve().parents[3]
GATE_REPO = os.environ.get("WINDOW238_REENTRY331")
COMMIT = "50b2ce34dc315be55660ebed3306d874e5ebb929"
GATE = "tools/experiments/gb202/wake_gate324/wake_gate324.py"
GATE_PIN = "12141632206cc656acfd244cdd0cdaa27a4e0917ada9f0b8b567c5cceb399340"
OBSERVER_PIN = "b4b47c3a2f13e5c1c0cb1db17a3972a15dc09d8ac23d18e52ff714933f9c6fc5"


def checked_module(source, expected, name):
    if sha256(source).hexdigest() != expected:
        raise ValueError("unexpected module")
    result = ModuleType(name)
    exec(compile(source, name, "exec", dont_inherit=True), vars(result))
    return result


@unittest.skipUnless(GATE_REPO and sys.platform == "linux", "provide local REENTRY331 Git tree on Linux")
class Queue333(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        blob = subprocess.check_output(["git", "-C", GATE_REPO, "show", f"{COMMIT}:{GATE}"])
        cls.gate = checked_module(blob, GATE_PIN, "gate331")
        cls.drain = checked_module((ROOT / "drain_observation.py").read_bytes(),
                                   OBSERVER_PIN, "drain333")
        cls.parse = staticmethod(parser(ROOT))

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.paths = {key: Path(tmp.name) / key / "output" for key in RANKS}
        for path in self.paths.values():
            path.parent.mkdir()
            path.write_bytes(b"NPROG1 9 10 1000\n")
        ctx = self.drain.observe(self.paths)
        self.observer = ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)
        self.fd = next(fd for fd, (key, _) in self.observer.tails.items() if key == "0")
        self.adapter = self.gate.SoleConsumerAdapter(self.observer)

    def append(self, key, data):
        with self.paths[key].open("ab", buffering=0) as writer:
            self.assertEqual(writer.write(data), len(data))

    def readable(self):
        return bool(select.select([self.fd], [], [], 0)[0])

    def ack_cycle(self, number):
        """Check exact LF and sequence recognition only, no worker or admission."""
        sequences = dict.fromkeys(RANKS, number)
        reads = {}
        self.observer.arm()
        earliest = time.perf_counter_ns()
        for key in RANKS:
            self.append(key, f"NDRAIN2 {number} fixture-{key}\n".encode())
        self.observer.wait(1, sequences, reads, return_when_ready=True)
        last = time.perf_counter_ns()
        self.assertEqual(set(reads), set(RANKS))
        for key in RANKS:
            data = self.paths[key].read_bytes()
            self.assertEqual(reads[key]["end_offset"], len(data))
            self.drain.checked_read(data, reads[key], number, earliest, last)
        self.assertFalse(self.observer.pending or self.observer.ready)

    def exercise(self, consume_before_snapshot):
        self.ack_cycle(1)
        for key in RANKS:
            self.append(key, b"NPROG1 10 10 0\n" + (b"" if key == "0" else b"NPROG1 11 10 0\n"))
        self.assertTrue(self.readable())
        # Test fixture only. We own all consumers here. Never clear a shared fd.
        if consume_before_snapshot:
            self.gate._validate_modify_events(os.read(self.fd, 65536))
            self.assertFalse(self.readable())

        probe = RankPass(self.paths, 10, self.parse, Path.read_bytes)
        marks = []
        now = 0

        def inspect():
            marks.append(now)
            ready = probe()
            return ready, None if ready else probe.stalled(), dict.fromkeys(RANKS, True)

        def publish():
            nonlocal now
            self.assertEqual(now, 0)
            now = 1_000_000
            self.append("0", b"NPROG1 11 10 0\n")

        def choose(fds, w, x, timeout):
            self.assertEqual(fds, [self.fd])
            self.assertEqual(timeout, 0.005)
            if not self.readable():
                publish()
            return select.select(fds, w, x, 0)

        def sleep(seconds):
            nonlocal now
            end = now + round(seconds * 1e9)
            if now == 0:
                publish()
            now = end

        result = self.gate.run_gate(
            self.gate.GateWindow(5_000_000), self.adapter, inspect, str,
            ready=lambda: True, current=lambda: True, stop=lambda: False, revoked=lambda: False,
            clock=lambda: now, select_fn=choose, sleep_fn=sleep)
        self.assertEqual(result["wake"], "notified")
        self.assertEqual(len(marks), 2)
        self.assertEqual(self.readable(), not consume_before_snapshot)
        self.assertTrue(probe())
        self.ack_cycle(2)
        return marks, result["status"], now

    def test_already_visible_row_spends_notification(self):
        self.assertEqual(self.exercise(False), ([0, 0], "stalled", 5_000_000))

    def test_only_new_notification_after_clean_snapshot(self):
        self.assertEqual(self.exercise(True), ([0, 1_000_000], "ready", 1_000_000))

    def test_armed_source_keeps_its_notification(self):
        self.observer.arm()
        self.append("0", b"NPROG1 10 10 0\n")
        self.assertTrue(self.readable())
        sleeps = []
        answer = self.gate.gate_wait(self.adapter, "0", self.gate.GateWindow(5_000_000),
                                     clock=lambda: 0, select_fn=self.fail, sleep_fn=sleeps.append)
        self.assertEqual(answer, ("fallback", "observer-busy"))
        self.assertEqual(sleeps, [0.005])
        self.assertTrue(self.readable())


if __name__ == "__main__":
    unittest.main()
