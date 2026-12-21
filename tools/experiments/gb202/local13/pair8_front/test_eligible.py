"""Pass the generated window.py as argv[1]. Only fictitious TCP rows are read."""
import ast
from ipaddress import IPv4Address
from pathlib import Path
import re
import sys
import unittest


def extract(path):
    tree = ast.parse(path.read_bytes())
    site, = (ast.literal_eval(node.value) for node in tree.body
             if isinstance(node, ast.Assign) and len(node.targets) == 1
             and isinstance(node.targets[0], ast.Name) and node.targets[0].id == "SITE")
    names = {"_need", "_ip", "_number", "_field", "front", "during", "_snapshot",
             "retained", "eligible_front"}
    defs = [node for node in ast.parse(site).body
            if isinstance(node, ast.FunctionDef) and node.name in names]
    if len(defs) != len(names) or {node.name for node in defs} != names:
        raise ValueError("unexpected front functions")
    return compile(ast.Module(body=defs, type_ignores=[]), "checked_site", "exec")


NS = 10**9
GO = 80 * NS
VIP, CLIENT = "192.0.2.1", "198.51.100.1"
PID = 1234
OWNER = 'users:(("python3",pid=1234,fd=5))'
LISTEN = f"LISTEN 0 128 {VIP}:30000 0.0.0.0:* {OWNER} ino:31 sk:5b <-> cubic"
NEW = (f"ESTAB 0 0 {VIP}:30000 {CLIENT}:44000 "
       f"{OWNER.replace('fd=5', 'fd=6')} ino:32 sk:5c <-> cubic")
RECEIVED = NEW + " bytes_received:283"
OK = RECEIVED + " bytes_sent:25 bytes_acked:25"
PEERS = {(CLIENT, 44000): (32, "5c")}
REJECTED = (ValueError, AssertionError, RuntimeError, TimeoutError)


def other(row):
    return row.replace("44000", "44001").replace("ino:32", "ino:33").replace("sk:5c", "sk:5d")


def view(*rows):
    return "\n".join((LISTEN, *rows)) + "\n"


class Observation:
    def __init__(self, *snapshots, age=0, read_ns=0, event=False, changed=False, revoked=False):
        self.snapshots = iter(snapshots)
        self.reads = 0
        self.clock = GO + age
        self.read_ns = read_ns
        self.event, self.changed, self.revoked = event, changed, revoked

    def raw(self):
        self.reads += 1
        self.clock += self.read_ns
        return next(self.snapshots)

    def active(self):
        if self.revoked and self.reads:
            raise RuntimeError("revoked")

    def count(self):
        return 17 + int(self.changed and self.reads > 0)

    def watch(self, ms):
        return [[self.clock, self.clock]] if self.event and self.reads else []


class EligibleTest(unittest.TestCase):
    functions = None

    def setUp(self):
        if self.functions is None:
            self.skipTest("supply the generated window.py")
        self.scope = dict(re=re, IPv4Address=IPv4Address, address=VIP, PROXY=PID, NS=NS)
        exec(self.functions, self.scope)

    def choose(self, obs):
        self.scope.update(now=lambda: obs.clock, raw_front=obs.raw, require_active=obs.active)
        return self.scope["eligible_front"](obs, 17, GO)

    def test_strict_read_still_required(self):
        for row in (NEW, RECEIVED):
            with self.subTest(row=row):
                with self.assertRaises(ValueError):
                    self.scope["front"](view(row), VIP, PID)
                with self.assertRaises(ValueError):
                    self.scope["during"](view(row), VIP, PID, PEERS)
                with self.assertRaises(REJECTED):
                    self.choose(Observation(*([view(row)] * 8)))

    def test_positive_response_or_departure(self):
        for sequence, expected in (((view(),), {}), ((view(OK),), PEERS),
                                   ((view(NEW), view(RECEIVED), view(OK)), PEERS),
                                   ((view(RECEIVED), view()), {}),
                                   ((view(other(OK), RECEIVED), view(other(OK))),
                                    {(CLIENT, 44001): (33, "5d")})):
            with self.subTest(sequence=sequence):
                obs = Observation(*sequence)
                self.assertEqual(self.choose(obs), expected)
                self.assertEqual(obs.reads, len(sequence))

    def test_no_unknown_or_replaced_peer(self):
        for new in (other(OK), OK.replace("pid=1234", "pid=1235"),
                    OK.replace("ino:32", "ino:34"), OK.replace("sk:5c", "sk:5e"),
                    OK.replace("ESTAB", "CLOSE-WAIT")):
            with self.subTest(new=new), self.assertRaises(REJECTED):
                self.choose(Observation(view(RECEIVED), view(new), view()))
        with self.assertRaises(REJECTED):
            self.choose(Observation(view(RECEIVED), view(OK, other(OK))))

    def test_invalid_is_not_pending(self):
        invalid = [RECEIVED + " bytes_sent:25", RECEIVED + " bytes_acked:25",
                   RECEIVED + " bytes_received:283", NEW + " bytes_received:0",
                   NEW + " bytes_received:-1", OK + " bytes_sent:25",
                   OK + " bytes_acked:25", OK.replace("acked:25", "acked:26"),
                   OK.replace("sent:25", "sent:0"), OK.replace("acked:25", "acked:0"),
                   RECEIVED.replace("pid=1234", "pid=1235"), RECEIVED.replace("ino:32", "ino:0")]
        for row in invalid:
            with self.subTest(row=row), self.assertRaises(REJECTED):
                self.choose(Observation(view(row), view(OK)))
        with self.assertRaises(REJECTED):
            self.choose(Observation(view(RECEIVED, RECEIVED), view(OK)))
        with self.assertRaises(REJECTED):
            self.choose(Observation(view(RECEIVED).replace("LISTEN 0", "LISTEN 1"), view(OK)))

    def test_no_regression_or_reappearance(self):
        before = view(OK, other(RECEIVED))
        with self.assertRaises(REJECTED):
            self.choose(Observation(before, view(RECEIVED, other(OK)), view(OK, other(OK))))
        with self.assertRaises(REJECTED):
            self.choose(Observation(before, view(other(RECEIVED)), view(OK, other(OK))))

    def test_accept_and_revocation(self):
        for key in ("event", "changed", "revoked"):
            with self.subTest(key=key), self.assertRaises(REJECTED):
                self.choose(Observation(view(RECEIVED), view(OK), **{key: True}))

    def test_budget_from_go_includes_read(self):
        self.assertEqual(self.choose(Observation(view(OK), age=2*NS-2, read_ns=1)), PEERS)
        for age in (2*NS-1, 2*NS):
            with self.subTest(age=age), self.assertRaises(REJECTED):
                self.choose(Observation(view(OK), age=age, read_ns=1))
        with self.assertRaises(REJECTED):
            self.choose(Observation(view(NEW), view(OK), age=NS, read_ns=NS//2))

    def test_no_ninth_read(self):
        obs = Observation(*([view(RECEIVED)] * 8 + [view(OK)]))
        with self.assertRaises(REJECTED):
            self.choose(obs)
        self.assertLessEqual(obs.reads, 8)


if __name__ == "__main__":
    EligibleTest.functions = extract(Path(sys.argv.pop(1)))
    unittest.main()
