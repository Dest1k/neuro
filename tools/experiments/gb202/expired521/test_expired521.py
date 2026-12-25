# SPDX-License-Identifier: MIT
import os
from pathlib import Path
import sys
import unittest

SOURCE = os.environ.get("NEURO_EXPIRED521_SOURCE")
if SOURCE:
    root = Path(SOURCE).resolve()
    sys.path.insert(0, str(root))
    sys.path.insert(0, str(root / "kimi"))
    from expired_listing import expired_listing
    from pin_guard import Refused

TABLE = "test"
RULES = """add element ip test vip { 10.0.0.1 timeout 50ms }
add element ip test local4 { 127.0.0.1 timeout 50ms }
add element ip test engine { "br0" timeout 50ms }
add chain ip test clients { type filter hook input priority -10; policy accept; }
add rule ip test clients ip daddr 10.0.0.1 tcp dport 30000 counter reject with tcp reset
"""
LIFETIME = (100, 100, 50, 200)


def listing(*, table=TABLE, elements=None, timeout=50, suffix=""):
    if elements is None:
        elements = {}
    rows = [f"table ip {table} {{"]
    for name, value in (("vip", "10.0.0.1"),
                        ("local4", "127.0.0.1"),
                        ("engine", '"br0"')):
        rows.extend((f"set {name} {{", "type ipv4_addr", "flags timeout",
                     f"timeout {timeout}ms"))
        if name in elements:
            rows.append(f"elements = {{ {value} expires {elements[name]} }}")
        rows.append("}")
    rows.extend((
        "chain clients {",
        "type filter hook input priority filter - 10; policy accept;",
        "ip daddr 10.0.0.1 tcp dport 30000 counter packets 1 bytes 2 reject with tcp reset",
        "}",
    ))
    rows.append("}")
    return "\n".join(rows) + suffix + "\n"


@unittest.skipUnless(SOURCE, "set NEURO_EXPIRED521_SOURCE to the reviewed copies")
class Expired521Test(unittest.TestCase):
    def check(self, raw, begin=200):
        return expired_listing(raw, TABLE, RULES, {}, begin, begin, LIFETIME)

    def test_expired_elements_and_empty_sets(self):
        for elements in ({}, {name: "0ms" for name in ("vip", "local4", "engine")}):
            with self.subTest(elements=elements):
                self.assertTrue(self.check(listing(elements=elements)))

    def test_live_element_rejected(self):
        with self.assertRaises(Refused):
            self.check(listing(elements={"vip": "1ms"}))

    def test_unbounded_element_rejected(self):
        raw = listing(elements={"vip": "0ms"}).replace(" expires 0ms", " timeout 50ms")
        with self.assertRaises(Refused):
            self.check(raw)

    def test_not_expired_rejected(self):
        with self.assertRaises(Refused):
            self.check(listing(), begin=199)

    def test_other_table_and_trailing_content_rejected(self):
        with self.assertRaises(Refused):
            self.check(listing(table="other"))
        with self.assertRaises(Refused):
            self.check(listing(suffix="extra"))

    def test_timeout_rule_and_counter_changes_rejected(self):
        with self.assertRaises(Refused):
            self.check(listing(timeout=49))
        with self.assertRaises(Refused):
            self.check(listing().replace("priority filter - 10", "priority filter - 11"))
        with self.assertRaises(Refused):
            self.check(listing().replace("counter packets 1 bytes 2",
                                         "counter packets 18446744073709551616 bytes 2"))

    def test_additional_set_rejected(self):
        with self.assertRaises(Refused):
            self.check(listing().replace("chain clients {", "set extra {\nchain clients {"))


if __name__ == "__main__":
    unittest.main()
