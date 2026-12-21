"""Only simulated time and calls. Verify evidence after a late memory result."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from first_fault import Fault, FirstFault
from retirement import Cycle


class LateReturn(unittest.TestCase):
    def test_age_failure_precedes_late_cycle(self):
        # Synthetic offsets for the last accepted sample and the current cycle.
        limit = 250_000_000
        previous = 1_000_000_000
        c = Cycle("sample", previous + 60_000_000)
        c.polls = [None] * 8
        c.calls[0] = (1000, -1)
        c.calls[1] = (2000, 9000)
        failed = previous + limit + 1
        self.assertLess(failed - c.lo, limit)
        f = FirstFault()
        c.abort()
        f.record("stale or inactive sampler", "retiring", intervals=c.intervals(),
                 age_ns=failed-previous, limit_ns=limit)
        c.calls[0] = (1000, 289_179_099)
        c.finish(c.lo + 290_000_000)
        f.record("slow NVML", "retiring", intervals=c.intervals(), gap_ns=c.end-c.lo)
        with self.assertRaises(Fault) as ctx:
            f.check()
        first = ctx.exception.mismatch["first"]
        late, = ctx.exception.mismatch["later"]
        self.assertTrue(c.cancel.is_set())
        self.assertEqual(first["age_ns"], limit+1)
        self.assertEqual(first["intervals"][0], late["intervals"][0])
        self.assertEqual(first["intervals"][1], (1000, -1))
        start, end = late["intervals"][1]
        self.assertEqual(end-start, 289_178_099)
        self.assertGreater(late["gap_ns"], limit)
        self.assertEqual(late["intervals"][2:4], ((2000, 9000), (-1, -1)))


if __name__ == "__main__":
    unittest.main()
