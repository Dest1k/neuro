"""Check generated text only. No sockets, external commands or kernel changes."""
import ast
from pathlib import Path
import runpy
import unittest

HERE = Path(__file__).resolve().parent
filter48 = runpy.run_path(str(HERE.parents[3]/"clock_drain48.py"))["filter48"]
api = runpy.run_path(str(HERE/"boundary.py"))
boundary, trial_reader = api["boundary"], api["trial_reader"]
ISSUE = "bc55-fedcba9876543210aabbccdd"
TAG = "solmaintp8fedcba987654"
SCOPE = "user.slice/user-64123.slice/session-34.scope"
READERS = ["system.slice/reader1.service", "system.slice/reader2.service"]
PROXY = "system.slice/proxy.service"
TARGETS = ("192.0.2.1", "127.0.0.1", "192.0.2.2")
PREFIX = f"add rule ip {TAG} "
VIP = PREFIX+"clients ip daddr @vip tcp dport 30000 "
LOCAL = PREFIX+"localout ip daddr @local4 tcp dport 30000 "
ENGINE = PREFIX+"localout ip daddr @engine tcp dport 30000 "
SYN = "tcp flags & (syn | ack) == syn "
DENY = SYN+"counter reject with tcp reset"


def standard(ttl=92000):
    return filter48(TAG, *TARGETS, READERS, PROXY, ttl)


class BoundaryTest(unittest.TestCase):
    def test_expiry(self):
        tree = ast.parse((HERE/"site.inc").read_text())
        call, = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
                 and isinstance(n.func, ast.Name) and n.func.id == "filter48"]
        self.assertEqual(ast.literal_eval(call.args[-1]), 92000)
        for ttl in (1, 92000, 125000):
            rows = boundary(standard(ttl), TAG, {}, SCOPE).splitlines()
            for group, addr in zip(("vip", "local4", "engine"), TARGETS):
                self.assertIn(f"add set ip {TAG} {group} {{ type ipv4_addr; flags timeout; timeout {ttl}ms; }}", rows)
                self.assertIn(f"add element ip {TAG} {group} {{ {addr} timeout {ttl}ms }}", rows)
            self.assertEqual(sum(r.startswith("add element ") for r in rows), 3)
        for ttl in (False, 0, -1, 125001, 92000.0):
            with self.assertRaises(ValueError):
                standard(ttl)

    def test_exact_rules(self):
        # Exhaustive comparison also excludes UID-wide and untimed exceptions.
        client = "198.51.100.1"
        for ports in ([], [65535, 1], list(range(32, 0, -1))):
            peers = dict.fromkeys((client, port) for port in ports)
            text = boundary(standard(), TAG, peers, SCOPE)
            rules = [r for r in text.splitlines() if r.startswith(("add rule ", "insert rule "))]
            self.assertEqual(rules, [
                *(LOCAL+SYN+f'socket cgroupv2 level 2 "{reader}" counter return' for reader in READERS),
                ENGINE+SYN+f'socket cgroupv2 level 2 "{PROXY}" counter return',
                LOCAL+f'socket cgroupv2 level 3 "{SCOPE}" counter return',
                LOCAL+DENY, ENGINE+DENY, VIP+DENY,
                PREFIX+'clients iifname != "lo" ip daddr @local4 tcp dport 30000 '+DENY,
                PREFIX+"forwarded ip daddr @engine tcp dport 30000 "+DENY,
                *(VIP+f"ip saddr {client} tcp sport {p} ct state established counter return"
                  for p in sorted(ports)),
                VIP+"counter drop",
            ])

    def test_invalid_boundary(self):
        base = standard()
        for bad in (TAG+"a", TAG[:-1], TAG+"\n"):
            with self.assertRaises(ValueError):
                boundary(base, bad, {}, SCOPE)
        for bad in (SCOPE.rsplit("/", 1)[0], SCOPE.replace("34", "0"),
                    SCOPE.replace("64123", "64124"), SCOPE+'" counter return'):
            with self.assertRaises(ValueError):
                boundary(base, TAG, {}, bad)
        for bad in (("::1", 1), ("bad", 1), *(("192.0.2.1", p) for p in (True, 1.0, 0, 65536))):
            with self.assertRaises((ValueError, AssertionError)):
                boundary(base, TAG, {bad: None}, SCOPE)
        with self.assertRaises(ValueError):
            boundary(base, TAG, {("192.0.2.1", i+1): None for i in range(33)}, SCOPE)
        for bad in (base.replace(VIP+DENY, ""), base.replace(LOCAL+DENY, ""), base+LOCAL+DENY+"\n"):
            with self.assertRaises(AssertionError):
                boundary(bad, TAG, {}, SCOPE)

    def test_trial_reader(self):
        self.assertEqual(trial_reader(TAG, ISSUE),
                         f"insert rule ip {TAG} localout ip daddr @local4 tcp dport 30000 "
                         f'socket cgroupv2 level 2 "system.slice/example-trial-{ISSUE}.service" counter return\n')
        for tag, issue in ((TAG[:-1]+"1", ISSUE), (TAG, ISSUE[:-1]), (TAG, ISSUE+"\n")):
            with self.assertRaises(AssertionError):
                trial_reader(tag, issue)


if __name__ == "__main__":
    unittest.main()
