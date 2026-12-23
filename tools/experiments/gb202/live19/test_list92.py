"""Synthetic LIST92 format and freshness checks. No network management commands."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from list92 import validate_fresh_listing


FULL = ("table ip example {\n"
        " set local4 { type ipv4_addr; elements = { 192.0.2.10 } }\n"
        " chain output { ip daddr @local4 counter return }\n"
        "}\n")


class List92(unittest.TestCase):
    def test_exact_fresh_full_listing_is_accepted(self):
        self.assertEqual(validate_fresh_listing(FULL, FULL, attempt_start_ns=5,
                                                obtained_ns=10, used_ns=15, until_ns=20), FULL)

    def test_terse_or_stateless_shortcut_cannot_pass_full_readback(self):
        for actual in (FULL.replace("elements = { 192.0.2.10 }", "elements = {  }"),
                       FULL.replace("counter ", "")):
            with self.subTest(actual=actual):
                with self.assertRaisesRegex(ValueError, "full readback mismatch"):
                    validate_fresh_listing(FULL, actual, attempt_start_ns=5,
                                           obtained_ns=10, used_ns=15, until_ns=20)

    def test_old_or_malformed_listing_time_is_rejected(self):
        cases = (
            dict(attempt_start_ns=15, obtained_ns=10, used_ns=16, until_ns=20),
            dict(attempt_start_ns=5, obtained_ns=10, used_ns=20, until_ns=20),
            dict(attempt_start_ns=-1, obtained_ns=10, used_ns=15, until_ns=20),
            dict(attempt_start_ns=5, obtained_ns=True, used_ns=15, until_ns=20),
            dict(attempt_start_ns=5, obtained_ns=10, used_ns=15, until_ns=True),
        )
        for times in cases:
            with self.subTest(times=times):
                with self.assertRaises(ValueError):
                    validate_fresh_listing(FULL, FULL, **times)


if __name__ == "__main__":
    unittest.main()
