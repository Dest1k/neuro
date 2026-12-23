"""Run one publication through real control pipes with no hardware attached."""
from contextlib import ExitStack
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here), str(here.parents[2])]
from fanout import publish
from inference_control import Decision, InferencePipe


class Publications(unittest.TestCase):
    def test_control_frames(self):
        for size in (1, 2, 4):
            with self.subTest(size=size), ExitStack() as stack:
                ranks = tuple(map(str, range(size)))
                pipes = {r: stack.enter_context(InferencePipe().owned()) for r in ranks}
                tick = iter(range(10, 99)).__next__
                for epoch, duty in enumerate((1000, 0, 0, 1000), 1):
                    r = publish(ranks, pipes, Decision(duty, False, "test"),
                                epoch, 9, 100, tick, stack.close)
                    self.assertEqual(list(r["writes"]), list(ranks))
                    self.assertEqual(r["duty"], [duty]*size)
                    self.assertEqual(r["sequences"], dict.fromkeys(ranks, epoch+1))
                    self.assertEqual(r["end_ns"], r["writes"][ranks[-1]][1])
                for pipe in pipes.values():
                    os.set_blocking(pipe.reader, False)
                    lines = os.read(pipe.reader, 1024).splitlines()
                    self.assertEqual([x.split()[2:] for x in lines], [
                        [str(i).encode(), str(d).encode(), str(int(i == 1)).encode()]
                        for i, d in enumerate((0, 1000, 0, 0, 1000), 1)])

    def test_partial_publication_withdraws_all(self):
        with ExitStack() as stack:
            ranks = ("0", "1", "2", "3")
            pipes = {r: stack.enter_context(InferencePipe().owned()) for r in ranks}
            pipes["1"].child_started()  # No reader left on this test pipe.
            close = Mock(side_effect=stack.close)
            with self.assertRaises(BrokenPipeError):
                publish(ranks, pipes, Decision(1000, False, "test"), 1,
                        0, 100, iter(range(10)).__next__, close)
            close.assert_called_once_with()
            self.assertFalse(any(p.active for p in pipes.values()))
            self.assertEqual([p.sequence for p in pipes.values()], [2, 1, 1, 1])

    def test_expiry_and_clock_regression(self):
        for ticks, count in (((5,), 0), ((1, 5), 1), ((1, 2, 1), 1), ((1, 2, 3, 5), 2)):
            with self.subTest(ticks=ticks):
                pipes = {"0": Mock(), "1": Mock()}
                for pipe in pipes.values():
                    pipe.send.return_value = 10
                close = Mock()
                with self.assertRaises(ValueError):
                    publish(tuple(pipes), pipes, Decision(0, False, "hold"), 2,
                            1, 5, iter(ticks).__next__, close)
                close.assert_called_once_with()
                self.assertEqual(sum(p.send.call_count for p in pipes.values()), count)

    def test_identity_change_cannot_redirect_a_grant(self):
        a, b, outsider = Mock(), Mock(), Mock()
        pipes = {"0": a, "1": b}
        close = Mock()
        def replace(decision):
            pipes["1"] = outsider
            return 1
        a.send.side_effect = replace
        with self.assertRaises(ValueError):
            publish(tuple(pipes), pipes, Decision(1000, False, "test"), 1,
                    0, 100, iter(range(10)).__next__, close)
        close.assert_called_once_with()
        b.send.assert_not_called()
        outsider.send.assert_not_called()


if __name__ == "__main__":
    unittest.main()
