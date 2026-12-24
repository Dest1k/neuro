# SPDX-License-Identifier: MIT
"""Reproduce the AB/BA comparison offline, keeping the two clocks separate."""
from hashlib import sha256
import json
import os
from pathlib import Path
import unittest


DATA = json.loads(Path(__file__).with_name("pairgap317-relative.json").read_bytes())
PAIRS = DATA["pairs"]
ARCHIVE = os.environ.get("WINDOW238_PAIRGAP317")


def sender_intervals(row):
    s = row["sender"]
    verify = s["verified"] - s["ready_end"]
    guard = s["guard_end"] - s["guard_start"]
    stop = s["check_start"] - s["formed"]
    if row["mode"] == "A":
        other = (s["prep_start"] - s["verified"]) + (s["guard_start"] - s["prep_end"])
    else:
        other = s["guard_start"] - s["verified"]
    return dict(first=s["ready_end"] - s["ready_start"],
                gap=s["check_start"] - s["ready_end"],
                second=s["check_end"] - s["check_start"],
                verify=verify, guard=guard, stop=stop, checks=verify + guard + stop,
                prep=s["prep_end"] - s["prep_start"], other=other,
                finish=s["formed"] - s["guard_end"],
                second_compile_hash=s["check_intent_start"] - s["check_start"],
                second_intent=s["check_intent_end"] - s["check_intent_start"])


def guest_intervals(row):
    g = row["guest"]
    age = g["check"] - g["ready"]
    return dict(ready_span=g["ready_span"], ready_to_entry=g["entry"] - g["ready"],
                entry_to_check=g["check"] - g["entry"], age=age,
                margin=DATA["limit_exclusive_ns"] - age)


class PairGap(unittest.TestCase):
    def test_sender_order(self):
        self.assertEqual(DATA["sender_clock"], "monotonic ns")
        self.assertEqual(DATA["input_bytes"], [40108, 12132])
        self.assertEqual([(r["i"], r["mode"]) for r in PAIRS],
                         [(1, "A"), (2, "B"), (3, "B"), (4, "A")])
        ready = ("ready_start", "ready_intent_start", "ready_intent_end",
                 "ready_response_start", "ready_response_end", "ready_end", "verified")
        prep = ("prep_start", "prep_end")
        check = ("guard_start", "guard_end", "formed", "check_start", "check_intent_start",
                 "check_intent_end", "check_response_start", "check_response_end",
                 "check_end", "verified_both")
        for r in PAIRS:
            s = r["sender"]
            self.assertEqual(s["ready_start"], 0)
            order = (ready + prep if r["mode"] == "A" else prep + ready) + check
            self.assertEqual(set(s), set(order))
            for first, second in zip(order, order[1:]):
                self.assertLess(s[first], s[second], (r["i"], first, second))

    def test_sender_intervals(self):
        samples = []
        for r in PAIRS:
            d = sender_intervals(r)
            in_gap = d["prep"] if r["mode"] == "A" else 0
            self.assertEqual(d["gap"], d["checks"] + d["finish"] + in_gap + d["other"])
            samples.append((d["first"], d["gap"], d["second"], d["prep"],
                            d["guard"], d["checks"], d["finish"]))
        self.assertEqual(samples, [
            (1948196140, 26228095, 1974292834, 38700, 23271984, 24585989, 1593406),
            (2010730266, 27792700, 1978168348, 29500, 24680489, 26146794, 1640406),
            (2009575861, 27028498, 1987078480, 26100, 23180684, 24492388, 2531009),
            (2008131157, 27091998, 1981913862, 35200, 23926686, 25357991, 1688907),
        ])

    def test_guest_original_ready(self):
        self.assertEqual(DATA["guest_clock"], "CLOCK_BOOTTIME ns")
        self.assertIs(DATA["boot_id_read"], False)
        self.assertEqual(DATA["limit_exclusive_ns"], 6_000_000_000)
        samples = []
        for r in PAIRS:
            self.assertEqual(r["guest"]["ready"], 0)
            d = guest_intervals(r)
            self.assertEqual(d["age"], d["ready_to_entry"] + d["entry_to_check"])
            self.assertGreater(d["margin"], 0)
            samples.append((d["ready_span"], d["ready_to_entry"], d["entry_to_check"],
                            d["age"], d["margin"]))
        self.assertEqual(samples, [
            (4822, 2007329352, 4396, 2007333748, 3992666252),
            (5273, 2005830225, 4292, 2005834517, 3994165483),
            (4880, 2007753849, 4940, 2007758789, 3992241211),
            (5205, 2008040064, 4696, 2008044760, 3991955240),
        ])

    def test_paired_differences_and_means(self):
        # B minus A in each block, including the reversed second block.
        for intervals, key, deltas, means in (
            (sender_intervals, "gap", (1564605, -63500), (26660046.5, 27410599)),
            (sender_intervals, "prep", (-9200, -9100), (36950, 27800)),
            (sender_intervals, "checks", (1560805, -865603), (24971990, 25319591)),
            (sender_intervals, "guard", (1408505, -746002), (23599335, 23930586.5)),
            (guest_intervals, "age", (-1499231, -285971), (2007689254, 2006796653)),
        ):
            with self.subTest(metric=key):
                a1, b1, b2, a2 = (intervals(r)[key] for r in PAIRS)
                self.assertEqual((b1 - a1, b2 - a2), deltas)
                self.assertEqual(((a1 + a2) / 2, (b1 + b2) / 2), means)
                self.assertEqual(means[1] - means[0], sum(deltas) / 2)

    @unittest.skipUnless(ARCHIVE, "requires the local clock-only archive")
    def test_local_projection(self):
        raw = (Path(ARCHIVE) / "relative.json").read_bytes()
        self.assertEqual(sha256(raw).hexdigest(),
                         "e1a03bcd3d2b66c801aa7ea18f9da68a73eaa8e2bba775958c86593e8e317653")
        src = json.loads(raw)
        for key in ("access_change", "grant", "hardware_trial", "boot_id_read"):
            self.assertIs(src[key], False)
        self.assertIsNone(src["agent_internal_marks"])
        self.assertEqual((src["sender_clock"], src["guest_clock"]),
                         ("time.monotonic_ns", "CLOCK_BOOTTIME"))
        self.assertEqual(src["order"], "ABBA")
        self.assertEqual(src["sizes"], DATA["input_bytes"])
        self.assertEqual(src["limit_exclusive_ns"], DATA["limit_exclusive_ns"])
        self.assertEqual((src["unique_intents"], src["verified_responses"]), (8, 8))
        for key in ("intent_sha256", "response_sha256"):
            self.assertEqual(len({h for r in src["rows"] for h in r[key]}), 8)
        for r, published in zip(src["rows"], PAIRS, strict=True):
            self.assertEqual((r["i"], r["mode"]), (published["i"], published["mode"]))
            self.assertIs(r["fresh"], True)
            marks = r["sender_marks_ns"]
            self.assertEqual(published["sender"],
                             {k: t - marks["ready_start"] for k, t in marks.items()})
            self.assertEqual(sender_intervals(published), r["sender_ns"])
            self.assertEqual(guest_intervals(published), r["guest_ns"])
