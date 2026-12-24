# SPDX-License-Identifier: MIT
"""Real anonymous NIF1 descriptors, synthetic permit, no child or device."""
from contextlib import ExitStack
from dataclasses import replace
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.inference_control import Decision, InferencePipe
from tools.experiments.gb202.decode359.publish359 import Publisher
from tools.experiments.gb202.decode359.test_publish359 import (
    GEN, LINES, NOW, PLAN, SAMPLE, STOP, WARM,
)


class Wire(unittest.TestCase):
    def test_pulse_then_ingress(self):
        for width in (1, 2, 4):
            with self.subTest(width=width), ExitStack() as stack:
                writers = tuple(stack.enter_context(InferencePipe().owned()) for _ in GEN)
                for writer in writers:
                    self.assertEqual(writer.send(Decision(0, False, "warm")), 2)
                adapter = Publisher(replace(PLAN, width=width), writers, GEN,
                                    clock=lambda: NOW, close_all=stack.close,
                                    armed=lambda op, stop: op == PLAN.operation and stop == STOP)
                adapter.publish(SAMPLE, LINES[:width], WARM[:width])
                adapter.revoke()
                adapter.revoke()
                for rank, writer in enumerate(writers):
                    lines = os.read(writer.reader, 2048).splitlines()
                    self.assertEqual(len(lines), 4)
                    frames = [list(map(int, row.split()[2:])) for row in lines]
                    self.assertEqual(frames, [[1, 0, 1], [2, 0, 0],
                                              [3, int(rank < width), 0], [4, 0, 1]])


if __name__ == "__main__":
    unittest.main()
