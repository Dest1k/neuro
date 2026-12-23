"""Exercise the local CPU measurement and the four-rank maps."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from frame_maps import frame_maps
from probe import measure


def example():
    return [dict(start_ns=2*j, end_ns=2*j+2, duty=[0, 1000, 500, 0],
                 sequences={str(i): j+i+1 for i in range(4)}) for j in range(3)]


class Validation(unittest.TestCase):
    def test_all_ranks(self):
        rows = example()
        before = deepcopy(rows)
        got = frame_maps(rows)
        self.assertEqual(rows, before)
        self.assertEqual(got, {str(i): {j+i+1: (2*j, 2*j+2, duty) for j in range(3)}
                               for i, duty in enumerate([0, 1000, 500, 0])})

    def test_reject(self):
        for name, value in (("start_ns", True), ("start_ns", 1), ("end_ns", 1),
                            ("end_ns", 2**63), ("duty", [0] * 3), ("duty", [True] * 4),
                            ("duty", [1001] * 4), ("sequences", {})):
            rows = example()
            rows[1][name] = value
            with self.assertRaises(ValueError):
                frame_maps(rows)
        for i in range(4):
            for bad in (0, i+1, i+3, True, 2**63):
                rows = example()
                rows[1]["sequences"][str(i)] = bad
                with self.assertRaises(ValueError):
                    frame_maps(rows)

    def test_restore_python_interval_on_failure(self):
        old = sys.getswitchinterval()

        def fail():
            raise ValueError("simulated stop")

        with self.assertRaisesRegex(ValueError, "simulated stop"):
            measure(fail, .001)
        self.assertEqual(sys.getswitchinterval(), old)


if __name__ == "__main__":
    unittest.main()
