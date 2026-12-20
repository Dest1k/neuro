# SPDX-License-Identifier: MIT
"""Replay BCEXIT7 NIF1 locally. No GPU, clock changes, server or operator permits."""
import select
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
BASE = "c5f35f78398722d74835479b75bac818553f6c62"
WALL = 1_800_000_000_000
STEADY = 10_000


def setUpModule():
    global nif, reader
    temp = tempfile.TemporaryDirectory()
    unittest.addModuleCleanup(temp.cleanup)
    root = Path(temp.name)
    for name in ("native/include/neuro/inference_gate.hpp", "native/host/inference_gate.cpp",
                 "tools/inference_control.py", "tools/vllm_signals.py"):
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(subprocess.check_output(["git", "show", f"{BASE}:{name}"], cwd=HERE))
    reader = root / "reader"
    subprocess.run(["g++", "-std=c++17", "-O2", "-pthread", "-I", root / "native/include",
                    root / "native/host/inference_gate.cpp", HERE / "reader.cpp",
                    "-Wl,--wrap=_ZNSt6chrono3_V212system_clock3nowEv",
                    "-Wl,--wrap=_ZNSt6chrono3_V212steady_clock3nowEv", "-o", reader], check=True)
    saved = sys.path.copy()
    sys.path.insert(0, str(root / "tools"))
    try:
        import inference_control as nif
        if Path(nif.__file__).resolve() != root / "tools/inference_control.py":
            raise RuntimeError("unexpected NIF1 source")
    finally:
        sys.path[:] = saved


class GateTest(unittest.TestCase):
    def replay(self, samples, offset=0, revoke=False):
        stamp = WALL + offset
        # Real anonymous pipe. Only the clocks in these two test processes are scripted.
        with patch.object(nif.time, "time_ns", return_value=stamp * 1_000_000), \
                patch.object(nif.time, "monotonic_ns", return_value=STEADY * 1_000_000), \
                nif.InferencePipe().owned() as writer:
            with subprocess.Popen([reader, str(writer.reader)], pass_fds=(writer.reader,),
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as child:
                try:
                    writer.child_started()
                    child.stdin.write(f"{stamp} {STEADY}\n")
                    child.stdin.flush()
                    self.assertTrue(select.select([child.stdout], [], [], 5)[0])
                    self.assertEqual(child.stdout.readline(), "0\n")  # initial HOLD with trim
                    writer.send(nif.Decision(1000, False, "full"))
                    if revoke:
                        writer.send(nif.Decision(0, True, "hold"))
                    timeline = "".join(f"{stamp + wall} {STEADY + elapsed}\n"
                                       for wall, elapsed in samples)
                    out, _ = child.communicate(timeline, timeout=5)
                    self.assertEqual(child.returncode, 0)
                finally:
                    if child.poll() is None:
                        child.kill()
        return list(map(int, out.splitlines()))

    def test_common_offset(self):
        for offset in (-86400000, -30000, 0, 30000, 86400000):
            with self.subTest(offset=offset):
                self.assertEqual(self.replay([(60, 60), (349, 349), (350, 350)], offset),
                                 [1000, 1000, -1])

    def test_before_write(self):
        for wall, elapsed in ((350, 20), (20, 350), (-1, 20)):
            with self.subTest(wall=wall, elapsed=elapsed), \
                    patch.object(nif.time, "time_ns", return_value=WALL * 1_000_000) as unix, \
                    patch.object(nif.time, "monotonic_ns", return_value=STEADY * 1_000_000) as mono, \
                    nif.InferencePipe().owned() as writer:
                with writer.prepare(nif.Decision(1000, False, "full")) as commit:
                    unix.return_value += wall * 1_000_000
                    mono.return_value += elapsed * 1_000_000
                    with self.assertRaises(TimeoutError):
                        commit(0)
                self.assertFalse(writer.active)

    def test_late_first_read_and_rewind(self):
        self.assertEqual(self.replay([(350, 350), (1, 351)]), [-1, -1])
        self.assertEqual(self.replay([(-1, 20), (10, 30)]), [-1, -1])

    def test_duplicate_cannot_extend_monotonic_expiry(self):
        self.assertEqual(self.replay([(60, 60), (61, 349), (62, 350)]), [1000, 1000, -1])

    def test_queued_revoke(self):
        self.assertEqual(self.replay([(1, 1)], revoke=True), [0])

    def test_first_read_blind_spot(self):
        # Compared to steady time, the wall clock advances 400 ms less.
        # The gate has no producer steady stamp. It accepts a 410 ms old grant.
        self.assertEqual(self.replay([(410, 410)]), [-1])
        self.assertEqual(self.replay([(10, 410), (349, 749), (350, 750)]), [1000, 1000, -1])


if __name__ == "__main__":
    unittest.main(verbosity=2)
