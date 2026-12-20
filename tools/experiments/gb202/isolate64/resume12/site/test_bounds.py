"""Pure checks of both deadlines. No clock or service operations."""
import unittest
from dataclasses import replace
from bounds import TTL, NS, Window, observed, conservative_stop

MS = 1_000_000


class Conditions(unittest.TestCase):
    def test_strict_window_and_prearmed_ttl(self):
        w = Window(0, 0, 0, NS, 130*NS, 301*NS)
        self.assertTrue(w.within(19*NS-1, 123*NS-1))
        self.assertFalse(w.within(19*NS, 100*NS))
        self.assertFalse(w.within(10*NS, 123*NS))
        self.assertEqual(replace(w, arm_access=NS).residual()[0], 18*NS)
        self.assertEqual(replace(w, external_window_end=290*NS).residual()[1], 113*NS)
        self.assertEqual(replace(w, external_access_end=120*NS).residual()[0], 14*NS)
        with self.assertRaises(ValueError):
            replace(w, arm_return=2*NS).residual()
        for bad in (True, 1.0, -1, 0):
            self.assertFalse(w.within(bad, NS))

    def test_sources(self):
        age = 10*MS
        left = (TTL-age)*1_000_000//1_020_000
        def ok(brake, lag=23*NS, hard=5*NS):
            return conservative_stop(age, 700*MS, brake, 20_000, lag, 20_000, hard)
        self.assertTrue(ok(left-700*MS-1))
        self.assertFalse(ok(left-700*MS))
        self.assertFalse(ok(100*MS, hard=800*MS))
        self.assertFalse(ok(100*MS, lag=16_200_000))
        self.assertFalse(ok(100*MS, lag=31*NS))
        self.assertFalse(ok(0))
        self.assertFalse(ok(True))

    def test_independent_expiry(self):
        # Measured 1246. The operator heartbeat is no stronger than a fresh sample.
        a = observed(14284711232,14987258432,17643684559,17643995233,
                     17534737172,17559544976,18742179378)
        self.assertEqual(a["brake_lower"], 2656426127)
        self.assertEqual(a["local_elapsed"], 1207442206)
        self.assertTrue(a["exceeds_even_at_entry"])
        self.assertGreater(a["local_margin"], 0)
        self.assertLess(a["observed_margin"], 0)
        with self.assertRaises(ValueError):
            observed(1,2,7,6,3,4,8)
