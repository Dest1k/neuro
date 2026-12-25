# SPDX-License-Identifier: MIT
"""Offline replay of EXPIRED521 with consistent time units and IPv4 targets."""
import hashlib
import os
from pathlib import Path
import runpy
import sys
import unittest
from unittest.mock import patch


def fixture():
    source = Path(os.environ["NEURO_EXPIRED521_SOURCE"]).resolve()
    validator = Path(os.environ["NEURO_EXPIRY522_SOURCE"]).resolve()
    original = Path(os.environ["NEURO_EXPIRED521_FIXTURE"])
    if hashlib.sha256(original.read_bytes()).hexdigest() != (
        "40162dfb822f526e2f88c9acb569f3a7054dcb0093e0a1b4206141dd83c2c32c"
    ):
        raise ValueError("unexpected EXPIRED521 fixture")
    # Keep both the published test file and the original validator intact.
    with patch.dict(sys.modules), patch.object(sys, "path", [str(source), *sys.path]):
        with patch.dict(os.environ, {"NEURO_EXPIRED521_SOURCE": ""}):
            scope = runpy.run_path(str(original))
        check = runpy.run_path(str(validator / "expired_listing.py"))["expired_listing"]
        from pin_guard import Refused
    return check, Refused, scope


@unittest.skipUnless(all(os.environ.get(k) for k in (
    "NEURO_EXPIRED521_SOURCE", "NEURO_EXPIRY522_SOURCE", "NEURO_EXPIRED521_FIXTURE"
)), "requires the isolated validator, original copies and synthetic fixture")
class Expiry(unittest.TestCase):
    def setUp(self):
        self.check, self.refused, self.data = fixture()
        self.rules = self.data["RULES"].replace('"br0"', "192.0.2.3")
        self.table = self.data["TABLE"]
        self.start = 1_000_000_000
        self.applied = self.start + 1_000_000
        self.expiry = self.applied + 50 * 1_000_000
        self.deadline = self.expiry + 1
        self.life = (self.start, self.applied, 50, self.deadline)

    def verify(self, *, life=None, begin=None, rules=None, **options):
        sample = self.deadline if begin is None else begin
        raw = self.data["listing"](**options).replace('"br0"', "192.0.2.3")
        return self.check(raw, self.table, self.rules if rules is None else rules,
                          {}, sample, sample + 1_000, self.life if life is None else life)

    def test_expired_or_empty(self):
        for names in ((), ("vip",), ("vip", "engine", "local4")):
            self.assertTrue(self.verify(elements={n: "0ms" for n in names}))

    def test_time_units_and_strict_boundary(self):
        for delta in (100, 49_999_999, 50_000_000):
            with self.subTest(delta=delta), self.assertRaises(self.refused):
                self.verify(life=(self.start, self.applied, 50, self.applied + delta))
        self.assertTrue(self.verify())

    def test_premature_read(self):
        with self.assertRaises(self.refused):
            self.verify(begin=self.deadline - 1)

    def test_non_integer_times(self):
        for v in (True, 50.0, "50"):
            with self.subTest(v=v), self.assertRaises(self.refused):
                self.verify(life=(self.start, self.applied, v, self.deadline))

    def test_wrong_address_type(self):
        with self.assertRaises(self.refused):
            self.verify(rules=self.data["RULES"])

    def test_live_and_modified(self):
        for options in (dict(elements={"engine": "1ms"}), dict(table="other"),
                        dict(timeout=51), dict(suffix="extra")):
            with self.subTest(options=options), self.assertRaises(self.refused):
                self.verify(**options)


if __name__ == "__main__":
    unittest.main()
