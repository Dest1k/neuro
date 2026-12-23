# SPDX-License-Identifier: MIT
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from compare import change, gpu0, samples


class Comparison(unittest.TestCase):
    def test_outer_edges_and_clock_uncertainty(self):
        trace = dict(mono_ns=500, boot_ns=1000, uncertainty_ns=10,
                     rows=[[0, 1, 2000, 400000, 80, 95], [1, 2, 2010, 401000, 81, 96]])
        self.assertEqual(samples(trace, "boot_ns", 1000, 2009), [])
        self.assertEqual(samples(trace, "boot_ns", 1000, 2010), [[2000, 400000, 80, 95]])
        self.assertEqual(samples(trace, "mono_ns", 1500, 2500), [[2010, 401000, 81, 96]])
        self.assertEqual(samples(trace, "mono_ns", 2501, 2499), [])
        self.assertIsNone(gpu0(None, {}, (1, 2)))

    def test_counter_ranges_are_crossed(self):
        def leg(lo, hi, duration):
            return dict(shared_minute_ths=(lo, hi), clients_ms=duration,
                        decode_intervals_per_second=100,
                        profile=dict(elapsed_us=60, claim_us=10, batch_us=49,
                                     outside_batch_and_claim_us=1))
        a, b = leg(80, 100, 1000), leg(96, 120, 1100)
        effect = change(a, b)
        self.assertAlmostEqual(effect["minute_pct"][0], -4)
        self.assertAlmostEqual(effect["minute_pct"][1], 50)
        self.assertEqual(effect["clients_delta_ms"], 100)
        with self.assertRaises(ValueError):
            change(leg(0, 5, 1000), b)


if __name__ == "__main__":
    unittest.main()
