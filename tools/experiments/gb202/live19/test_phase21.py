"""CPU-only tests for phase-specific clock selection and retained samples."""
import unittest

from phase21 import GAP, RETIRING, observation_clock, verify_cycles


def sample(start=20, duration=RETIRING):
    release = 20 + RETIRING
    return dict(prehold_ns=1, release_ns=release, held_ns=release+1,
                first_strict_end_ns=release+GAP, max_gap_ns=GAP,
                retiring_gap_ns=RETIRING, split_ns=duration,
                intervals=[start] + [[0, duration] for _ in range(25)],
                phases=dict(retiring=dict(count=1, start_ns=20, end_ns=release),
                            held=dict(count=2, start_ns=release+1, end_ns=release+GAP+1)))


class Policy(unittest.TestCase):
    def test_clock(self):
        self.assertEqual(observation_clock(1, 200, False, None), (1, 250000000))
        self.assertEqual(observation_clock(1, 200, True, None), (200, 850000000))
        self.assertEqual(observation_clock(1, 200, True, 200), (200, 250000000))
        self.assertEqual(observation_clock(201, 202, False, 200), (201, 250000000))

    def test_retirement(self):
        for elapsed in (306000000, 314000000, 850000000):
            self.assertTrue(verify_cycles(sample(duration=elapsed)))

    def test_strict(self):
        held = sample()["held_ns"]
        self.assertTrue(verify_cycles(sample(1, GAP)))
        self.assertTrue(verify_cycles(sample(held, GAP-1)))
        for start, duration in [(1, GAP+1), (held, GAP), (held-1, 1),
                                (2, 1), (held-2, 2), (20, RETIRING+1)]:
            with self.subTest(start=start, duration=duration), self.assertRaises(AssertionError):
                verify_cycles(sample(start, duration))

    def test_stale(self):
        good = sample()
        for key in ("first_strict_end_ns", "max_gap_ns", "release_ns",
                    "held_ns", "retiring_gap_ns"):
            with self.subTest(key=key), self.assertRaises(AssertionError):
                verify_cycles(dict(good, **{key: good[key]+1}))

    def test_incomplete(self):
        for n in (24, 26):
            data = sample()
            data["intervals"] = [20] + [[0,1] for _ in range(n)]
            with self.assertRaises(AssertionError):
                verify_cycles(data)

    def test_false_boundary(self):
        data = sample()
        data["phases"]["retiring"]["end_ns"] -= 1
        with self.assertRaises(AssertionError):
            verify_cycles(data)


if __name__ == "__main__":
    unittest.main()
