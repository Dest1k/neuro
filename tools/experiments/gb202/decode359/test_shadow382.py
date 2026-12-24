# SPDX-License-Identifier: MIT
from dataclasses import replace
from pathlib import Path
import socket
import struct
import sys
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.decode359.probe359 import Engine, Gateway, Plan, Safety
from tools.experiments.gb202.decode359.shadow382 import Controls, Shadow, Slot
from tools.experiments.gb202.decode359.tap359 import Emitter

PLAN = Plan("fixture", 1, "gen", ("a", "b"), 1, 1, 100, 40, 100, 50, 100)
DATA = Controls(
    Gateway(25, 100, 1, PLAN.rids, True, True),
    Engine(25, 100, "gen", 2, 0, 0, 0, 2, 10, False, 100, True),
    Safety(25, 100, "fixture", True, True, 60),
    (Slot("a", 1, 100, 100, True, 10), Slot("b", 1, 100, 100, True, 11)),
    time.CLOCK_BOOTTIME)


def feed(c, kind, stamp, count=-1, now=30, skip=0):
    c.feed(struct.pack("!cIQi", kind, c.sequence + 1 + skip, stamp, count), now)


def pair(data=DATA, now=30):
    shadow = Shadow(PLAN, clock=lambda: now)
    shadow.controls = data
    a, b = shadow.channels
    feed(a, b"S", 10)
    feed(b, b"S", 11)
    return shadow


def finish_pair(shadow):
    a, b = shadow.channels
    feed(a, b"T", 20, 1)
    feed(b, b"T", 21, 1)
    return shadow


class Join(unittest.TestCase):
    def test_real_wire_and_immediate_close(self):
        shadow = Shadow(PLAN, clock=lambda: 30)
        shadow.controls = DATA
        pipes = []
        for _ in shadow.channels:
            w, r = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            self.addCleanup(w.close)
            self.addCleanup(r.close)
            w.setblocking(False)
            r.settimeout(0.1)
            pipes.append((Emitter(w), r))
        def send(i, *args):
            emitter, reader = pipes[i]
            emitter(*args)
            shadow.channels[i].feed(reader.recv(100), 30)
        send(1, b"S", 11)
        send(1, b"T", 21, 1)
        self.assertIsNone(shadow.outcome)
        send(0, b"S", 10)
        send(0, b"T", 20, 1)
        self.assertEqual((shadow.outcome, shadow.decision_ns), ("decode", 30))
        send(0, b"Z", 22)
        self.assertEqual(shadow.stopped, "finished")
        self.assertEqual(shadow._probe.decide(31, None).reason, "spent")

    def test_no_backdating_or_cross_clock(self):
        self.assertEqual(finish_pair(pair(now=26)).stopped, "time-order")
        self.assertEqual(finish_pair(pair(replace(DATA, clock_id=time.CLOCK_MONOTONIC))).stopped,
                         "sources")
        shadow = pair()
        feed(shadow.channels[0], b"T", 20, 1, now=29)
        self.assertEqual(shadow.stopped, "time-order")

    def test_wrong_slot_or_sent(self):
        for slots in (DATA.slots[::-1], (DATA.slots[0],)*2,
                      tuple(replace(x, body_sent_ns=2) for x in DATA.slots)):
            result = finish_pair(pair(replace(DATA, slots=slots)))
            self.assertEqual(result.stopped, "assembly")
            self.assertIsNone(result.outcome)
        derived = tuple(replace(x, body_sent_ns=None) for x in DATA.slots)
        self.assertEqual(finish_pair(pair(replace(DATA, slots=derived))).outcome, "decode")

    def test_close_missing_packet_and_demand(self):
        for cause in ("finished", "order", "transport", "demand", "expired"):
            sh = pair()
            a, b = sh.channels
            feed(a, b"T", 20, 1)
            if cause == "finished":
                feed(a, b"Z", 21)
            elif cause == "order":
                feed(a, b"T", 22, 3, skip=1)
            elif cause == "transport":
                b.close()
            else:
                sh.revoke(cause)
            feed(b, b"T", 21, 1)
            self.assertEqual(sh.stopped, cause)
            self.assertIsNone(sh.decision_ns)

    def test_stale_or_missing_spends_once(self):
        for controls, expected in (
                (None, None),
                (replace(DATA, engine=replace(DATA.engine, at_ns=21)), "unconfirmed-stream"),
                (replace(DATA, gateway=replace(DATA.gateway, expires_ns=60)), "uncovered-source"),
                (replace(DATA, engine=replace(DATA.engine, generation="old")), "engine"),
                (replace(DATA, engine=replace(DATA.engine, waiting=1)), "engine")):
            sh = finish_pair(pair(controls))
            self.assertEqual(sh.outcome, expected)
            sh.controls = DATA
            feed(sh.channels[1], b"T", 22, 2)
            self.assertEqual(sh.outcome, expected)
            self.assertEqual(sh._probe.decide(32, None).reason, "spent")

    def test_constant_storage_and_largest_gap(self):
        sh = pair()
        a, b = sh.channels
        for i in range(4096):
            feed(a, b"T", 12 if i == 0 else (23 if i == 4095 else 20), i+1)
        feed(b, b"T", 21, 1)
        self.assertEqual((len(a.groups), a.first, a.latest, a.gap, a.received), (1, 12, 23, 8, 30))
        self.assertEqual(sh.outcome, "decode")

    def test_revoke_during_final_clock_read(self):
        def clock():
            sh.revoke()
            return 30
        sh = Shadow(PLAN, clock=clock)
        sh.controls = DATA
        feed(sh.channels[0], b"S", 10)
        feed(sh.channels[1], b"S", 11)
        finish_pair(sh)
        self.assertEqual(sh.stopped, "demand")
        self.assertIsNone(sh.outcome)


if __name__ == "__main__":
    unittest.main()
