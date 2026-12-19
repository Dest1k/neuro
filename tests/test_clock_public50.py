"""One-use synthetic connections. All application data stays in anonymous pairs."""

import socket
import sys
import unittest
from unittest.mock import patch

from tools.clock_public50 import (
    BRIDGE,
    EDGE,
    MS,
    NS,
    RTT,
    Admission,
    Case,
    Exchange,
    Reject,
    elapsed,
    remaining,
    reply,
    validate,
)

NOW = 1_800_000_000 * NS


def tick(ns):
    return NOW + ns, ns, ns


class Limits(unittest.TestCase):
    def test_deadlines_include_waiting_and_queue(self):
        for opened, limit in [(None, BRIDGE), (tick(60 * MS), 60 * MS + EDGE)]:
            for reserve in (0, RTT):
                boundary = limit - reserve
                self.assertEqual(
                    remaining(tick(0), opened, tick(boundary - 1), reserve), reserve + 1
                )
                with self.assertRaisesRegex(Reject, "expired"):
                    remaining(tick(0), opened, tick(boundary), reserve)
        with self.assertRaisesRegex(Reject, "expired"):
            remaining(tick(0), tick(0), tick(2150 * MS))

    def test_clock_discontinuity(self):
        for now in [(NOW + 4 * MS, MS, MS), (NOW + MS, MS, 2 * MS), (NOW, -1, 0)]:
            with self.assertRaisesRegex(Reject, "clock"):
                elapsed(tick(0), now)

    def test_spacing_and_retention(self):
        gate = Admission()
        gate.take(b"abcdefgh", 0)
        with self.assertRaisesRegex(Reject, "spacing"):
            gate.take(b"12345678", 2 * NS - 1)
        gate.take(b"12345678", 2 * NS)
        with self.assertRaisesRegex(Reject, "duplicate"):
            gate.take(b"abcdefgh", 2400 * NS - 1)
        gate.take(b"abcdefgh", 2400 * NS)
        with self.assertRaisesRegex(Reject, "nonce"):
            gate.take(bytes(8), 2402 * NS)

    def test_response_binding(self):
        key = b"abcdefgh"
        packet = reply(key, NOW, NOW + MS)
        self.assertTrue(validate(packet, key, 2 * MS, NOW)["nonce_ok"])
        for bad in [
            packet[:-1],
            packet + b"x",
            b"\x64" + packet[1:],
            packet[:1] + b"\x0f" + packet[2:],
            reply(key, NOW, NOW + 3 * MS),
            reply(key, NOW, NOW - MS),
        ]:
            with self.assertRaises(Reject):
                validate(bad, key, 2 * MS, NOW)
        with self.assertRaisesRegex(Reject, "echo"):
            validate(packet, b"87654321", NS, NOW)
        with self.assertRaisesRegex(Reject, "source-age"):
            validate(packet, key, NS, NOW + 16 * NS)


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux socket timestamps")
class LocalSockets(unittest.TestCase):
    @staticmethod
    def fixture(mode="ready", fault="", wait=0):
        return Exchange(
            mode, Case(0, 0, 0, 0, 0, wait), (Admission(), Admission()), fault
        )

    def test_modes_have_distinct_send_boundaries(self):
        for mode in ("cold", "hello", "ready"):
            probe = self.fixture(mode)
            with (
                patch.object(socket.socket, "connect", side_effect=AssertionError),
                patch.object(socket.socket, "bind", side_effect=AssertionError),
                patch.object(socket, "getaddrinfo", side_effect=AssertionError),
            ):
                probe.acquire({}, {})
            t = probe.marks
            self.assertEqual(t["send"] < t["hello"], mode == "cold")
            self.assertEqual(t["ready"] < t["send"], mode == "ready")
            self.assertLess(max(t["send"], t["ready"]), t["frame"])
            self.assertLess(t["eof"], t["delivery"])
            self.assertEqual(probe.source_sends, 1)
            with self.assertRaisesRegex(Reject, "spent"):
                probe.acquire({}, {})

    def test_no_retry_or_fallback(self):
        for fault in (
            "before-open",
            "connect",
            "early",
            "eof",
            "revoked",
            "name",
            "before-source",
            "short",
            "extra",
            "after-source",
            "before-delivery",
        ):
            probe = self.fixture(fault=fault)
            with self.subTest(fault=fault):
                with self.assertRaises(Reject):
                    probe.acquire({}, {})
                self.assertNotIn("delivery", probe.marks)
                self.assertEqual(
                    probe.source_sends,
                    int(fault in ("short", "extra", "after-source", "before-delivery")),
                )
                with self.assertRaisesRegex(Reject, "spent"):
                    probe.acquire({}, {})

    def test_bridge_span_excludes_prep(self):
        probe = self.fixture(fault="long-span", wait=90 * MS)
        with self.assertRaisesRegex(Reject, "order"):
            probe.acquire({}, {})
        self.assertIn("eof", probe.marks)
        self.assertNotIn("delivery", probe.marks)
        self.assertEqual(probe.source_sends, 1)

    def test_stale_before_request(self):
        probe = self.fixture(wait=750 * MS)
        with self.assertRaisesRegex(Reject, "expired"):
            probe.acquire({}, {})
        self.assertNotIn("send", probe.marks)
        self.assertEqual(probe.source_sends, 0)


class SavedMeasurements(unittest.TestCase):
    def test_timeline_and_pair_verdicts(self):
        import csv
        from collections import defaultdict
        from pathlib import Path

        groups = defaultdict(list)
        path = Path(__file__).resolve().parents[1] / "docs/gb202-public50-20261219.csv"
        with path.open(encoding="utf-8", newline="") as stream:
            for record in csv.DictReader(stream):
                profile, mode = record["profile"], record["mode"]
                r = {
                    k: int(v)
                    for k, v in record.items()
                    if v and k not in ("profile", "mode", "failed")
                }
                groups[profile, r["trial"], mode].append(r)
                t = {k[3:-3]: v for k, v in r.items() if k.startswith("at_")}
                self.assertEqual(t["begin"], 0)
                self.assertEqual(r["source_sends"], 1)
                self.assertEqual(t["send"] < t["hello"], mode == "cold")
                self.assertEqual(t["ready"] < t["send"], mode == "ready")
                self.assertLess(max(t["ready"], t["ingress"]), t["frame"])
                tail = [
                    t[k]
                    for k in (
                        "frame",
                        "name",
                        "source_send",
                        "source_receive",
                        "source_reply",
                        "edge_receive",
                        "edge_write",
                        "eof",
                        "delivery",
                        "read",
                    )
                ]
                self.assertEqual(tail, sorted(set(tail)))
                self.assertEqual(t["read"] - t["send"], r["age_ns"])
                self.assertLess(t["read"], BRIDGE)
                self.assertLess(t["edge_write"] - t["accept"], EDGE)
                self.assertLess(r["age_ns"], 1300 * MS)
                self.assertLessEqual(r["rtt_ns"], r["sample_ns"])
                self.assertEqual(
                    r["hi_ns"] - r["lo_ns"],
                    r["rtt_ns"] - r["server_span_ns"] + 2 * r["reserve_ns"] + 1,
                )
                self.assertEqual(
                    bool(r["accepted"]),
                    r["rtt_ns"] <= RTT and r["hi_ns"] <= NS and r["lo_ns"] > 0,
                )
                self.assertEqual(bool(record["failed"]), not r["accepted"])
        self.assertEqual(len(groups), 13)
        for group in groups.values():
            first = group[0]
            self.assertEqual(len(group), 1 + first["accepted"])
            if len(group) == 2:
                second = group[1]
                width = min(first["hi_ns"], second["hi_ns"]) - max(
                    first["lo_ns"], second["lo_ns"]
                )
                self.assertEqual(second["overlap_ns"], width)
                self.assertTrue(
                    second["accepted"] and second["overlap_ok"] and width > 0
                )
