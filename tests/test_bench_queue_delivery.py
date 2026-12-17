"""Verify the timing evidence parser without starting a worker."""
import unittest

from tools.bench_queue_delivery import report

LOG = b"Q 2 5\nQ 3 7\nB 1 4\n"
COUNTERS = b"jobs 1 attempts 4 tiles 245760 found 2 sent 2 accepted 2 bad 0 stale 0 unknown 0\n"


class DeliveryTest(unittest.TestCase):
    def test_tail_and_barrier(self):
        # One of two acknowledged solutions arrived after the timed cutoff.
        result = report(LOG, COUNTERS, 1)
        self.assertEqual(result["queue_us"], [5, 7])
        self.assertEqual(result["waits"], 1)
        self.assertEqual(result["blocked_us"], 4)
        self.assertEqual(result["receipts"], 1)

    def test_missing_or_repeated_row(self):
        for log in (LOG[6:], LOG[:12], LOG.replace(b"Q 3", b"Q 2"), LOG.replace(b"B 1", b"B 3")):
            with self.assertRaises(ValueError):
                report(log, COUNTERS, 1)

    def test_incomplete_or_wrong_worker(self):
        for row in (b"", COUNTERS.replace(b"accepted 2", b"accepted 1"),
                    COUNTERS.replace(b"245760", b"32768"), COUNTERS.replace(b"jobs 1", b"jobs 2")):
            with self.assertRaises(ValueError):
                report(LOG, row, 1)

    def test_unmatched_peer(self):
        for count in (0, 3):
            with self.assertRaises(ValueError):
                report(LOG, COUNTERS, count)


if __name__ == "__main__":
    unittest.main()
