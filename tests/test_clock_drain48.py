"""Synthetic IPv4 sockets, no live reads or changes."""

import unittest

from tools.clock_drain48 import filter48
from tools.clock_sockets48 import paired_window48, socket_pairs48

HEADER = "sl local_address rem_address st tx_queue rx_queue\n"
LO = "0100007F:7530"
CLIENT = "0100007F:B123"
BRIDGE = "010200C0:B124"
ENGINE = "020200C0:7530"
EMPTY = "00000000:0000"


def row(src, dst=EMPTY, inode=1, state="01", queues="0:0"):
    return f"1: {src} {dst} {state} {queues} 00:0 0 0 0 {inode}\n"


HOST = HEADER + row(LO, state="0A")
MODEL = HEADER + row(ENGINE, state="0A")
LOCAL = row(CLIENT, LO, 8) + row(LO, CLIENT, 9)
BRIDGE_OUT = row(BRIDGE, ENGINE, 12)
BRIDGE_IN = row(ENGINE, BRIDGE, 16)


def pair(host, model):
    return socket_pairs48(host, model, "127.0.0.1", "192.0.2.2", {8}, {12})


class SocketTests(unittest.TestCase):
    def test_idle_and_complete(self):
        self.assertEqual(pair(HOST, MODEL), "paired")
        self.assertEqual(pair(HOST + LOCAL + BRIDGE_OUT, MODEL + BRIDGE_IN), "paired")
        self.assertEqual(pair(HOST, MODEL + row(ENGINE, BRIDGE, 0, "06")), "paired")

    def test_unmatched_both_directions(self):
        for h, m in ((LOCAL, BRIDGE_IN), (BRIDGE_OUT, ""), (row(LO, CLIENT), "")):
            self.assertEqual(pair(HOST + h, MODEL + m), "unmatched")

    def test_ownership(self):
        for inode, expected in ((0, "unowned"), (12, "sender"), (99, "sender")):
            self.assertEqual(pair(HOST + row(CLIENT, LO, inode), MODEL), expected)
        self.assertEqual(
            pair(HOST + row(BRIDGE, ENGINE, 8), MODEL + BRIDGE_IN), "sender"
        )

    def test_backlog_and_delivery(self):
        for q, why in [("0:1", "receive-queue"), ("1:0", "send-queue")]:
            self.assertEqual(pair(HOST, MODEL + row(ENGINE, BRIDGE, queues=q)), why)
        for state in ("02", "03", "04", "08"):
            self.assertEqual(
                pair(HOST + row(LO, CLIENT, state=state), MODEL), "transition"
            )
        backlog = HEADER + row(LO, state="0A", queues="0:1")
        self.assertEqual(pair(backlog, MODEL), "receive-queue")

    def test_duplicate_and_malformed(self):
        self.assertEqual(pair(HOST + LOCAL + LOCAL, MODEL), "duplicate")
        self.assertEqual(pair(HEADER, MODEL), "listeners")
        for table in ("", "other", HEADER + "0: bad"):
            with self.assertRaises(ValueError):
                pair(table, MODEL)

    def test_reset_streak(self):
        ok, history = paired_window48(
            iter(["paired", "unmatched", "paired", "paired"]).__next__, lambda: 0
        )
        self.assertTrue(ok)
        self.assertEqual(len(history), 4)
        ok, history = paired_window48(lambda: "sender", lambda: 0)
        self.assertFalse(ok)
        self.assertEqual(len(history), 8)

    def test_deadline(self):
        for end in (249999999, 250000000, 250000001):
            clock = iter([0, 0, 100000000, 110000000, end])
            ok, _ = paired_window48(lambda: "paired", clock.__next__)
            self.assertEqual(ok, end < 250000000)


class RulesTests(unittest.TestCase):
    def setUp(self):
        self.args = [
            "lab48",
            "192.0.2.1",
            "127.0.0.1",
            "192.0.2.2",
            ["a.slice/r.service"],
            "a.slice/p.service",
        ]

    def test_only_new_connections(self):
        rules = filter48(*self.args)
        self.assertEqual(rules.count("reject with tcp reset"), 5)
        self.assertEqual(rules.count("timeout 125000ms"), 6)
        for line in rules.splitlines():
            if line.startswith("add rule"):
                self.assertIn("tcp flags & (syn | ack) == syn", line)
                if "return" in line:
                    self.assertIn("socket cgroupv2 level 2", line)
                    self.assertNotIn("@vip", line)

    def test_invalid_inputs(self):
        for key, value in [
            (0, "x\n"),
            (1, "::1"),
            (1, self.args[2]),
            (4, []),
            (5, 'a.slice/"'),
        ]:
            args = self.args.copy()
            args[key] = value
            with self.assertRaises(ValueError):
                filter48(*args)
        for ttl in (0, True, 125001):
            with self.assertRaises(ValueError):
                filter48(*self.args, ttl_ms=ttl)


class InodeTests(unittest.TestCase):
    def test_scoped_read(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from tools.clock_sockets48 import observe_pairs48

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            proc = root / "proc"
            groups = root / "groups"
            reader = "a.slice/reader.service"
            proxy = "a.slice/relay.service"
            for group, pid, inode in [(reader, "12", 8), (proxy, "13", 12)]:
                (groups / group).mkdir(parents=True)
                (groups / group / "cgroup.procs").write_text(pid)
                p = proc / pid
                (p / "fd").mkdir(parents=True)
                (p / "fd/1").symlink_to(f"socket:[{inode}]")
                (p / "cgroup").write_text("0::/" + group)
                (p / "comm").write_text("docker-proxy")
            (proc / "net").mkdir()
            (proc / "14/net").mkdir(parents=True)
            (proc / "net/tcp").write_text(HOST + LOCAL + BRIDGE_OUT)
            (proc / "14/net/tcp").write_text(MODEL + BRIDGE_IN)
            args = (proc, groups, 14, "127.0.0.1", "192.0.2.2", [reader], proxy)
            self.assertEqual(observe_pairs48(*args), "paired")
            (proc / "13/comm").write_text("unrelated")
            self.assertEqual(observe_pairs48(*args), "sender")
            (proc / "12/cgroup").write_text("0::/unknown")
            with self.assertRaises(ValueError):
                observe_pairs48(*args)
