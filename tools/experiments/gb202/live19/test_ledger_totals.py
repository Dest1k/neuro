"""Synthetic single-job checkpoints. No GPU or network access."""
from io import BytesIO
from pathlib import Path
from struct import pack
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ledger_totals import reconcile


class LedgerTotals(unittest.TestCase):
    def check_run(self, suffix, **changes):
        fields = dict(tag=4, retired_series=1, tail_misses=0, tail_accepted=0,
                      tail_cancelled=0, attempts=64, receipts=0)
        return reconcile(BytesIO(suffix), **dict(fields, **changes))

    def test_pair25_shape(self):
        # Synthetic assignment of a cancellation. The original tag 1 lost it.
        data = pack("<I7Q", 0, 3007, 0, 1, 0, 0, 0, 0)
        counts = dict(retired_series=47, tail_misses=38, tail_cancelled=1, attempts=3045)
        self.assertEqual(self.check_run(data, **counts),
                         dict(misses=3045, accepted=0, cancelled=2, attempts=3045))
        with self.assertRaises(ValueError):
            self.check_run(b"", tag=1, **counts)
        with self.assertRaises(ValueError):
            self.check_run(data, cancelled=1, **counts)

    def test_accepted_hits_and_full_series_boundary(self):
        data = pack("<I7Q", 0, 61, 2, 1, 0, 0, 0, 0)
        counts = dict(tail_accepted=1, attempts=64, receipts=3, cancelled=1)
        self.assertEqual(self.check_run(data, **counts),
                         dict(misses=61, accepted=3, cancelled=1, attempts=64))
        for change in (dict(attempts=65), dict(receipts=2), dict(retired_series=2)):
            with self.assertRaises(ValueError):
                self.check_run(data, **dict(counts, **change))
        self.assertEqual(self.check_run(pack("<I7Q", 0, 64, 0, 0, 0, 0, 0, 0))["attempts"], 64)

    def test_legacy_hot_prefix_only(self):
        counts = dict(tag=1, retired_series=0, tail_misses=60, tail_accepted=1,
                      tail_cancelled=2, attempts=61, receipts=1)
        self.assertEqual(self.check_run(b"", **counts)["cancelled"], 2)
        with self.assertRaises(ValueError):
            self.check_run(b"\x00", **counts)
        with self.assertRaises(ValueError):
            self.check_run(b"", **dict(counts, tail_cancelled=3))

    def test_excluded_outcomes_do_not_earn_credit(self):
        for i in range(4):
            excluded = [int(i == j) for j in range(4)]
            with self.assertRaises(ValueError):
                self.check_run(pack("<I7Q", 0, 63, 0, 0, *excluded), attempts=63)

    def test_invalid_framing_and_counts(self):
        data = pack("<I7Q", 0, 64, 0, 0, 0, 0, 0, 0)
        for bad in (b"", data[:-1], data + b"\x00", b"\x01" + data[1:]):
            with self.assertRaises(ValueError):
                self.check_run(bad)
        for change in (dict(tag=2), dict(tag=3), dict(tag=4.0), dict(retired_series=True),
                       dict(tail_misses=-1, attempts=63), dict(attempts=64.0),
                       dict(receipts=False), dict(cancelled=False)):
            with self.assertRaises(ValueError):
                self.check_run(data, **change)
        with self.assertRaises(ValueError):
            self.check_run(bytes(60), retired_series=0, attempts=0)
        with self.assertRaises(ValueError):
            self.check_run(pack("<I7Q", 0, 1 << 63, 0, 1 << 63, 0, 0, 0, 0),
                           retired_series=1 << 58, attempts=1 << 63)


if __name__ == "__main__":
    unittest.main()
