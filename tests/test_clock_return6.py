"""Saved counterexamples projected onto the pure backstop. No operational I/O."""

import json
import unittest
from dataclasses import replace
from functools import partial
from pathlib import Path

from tools import clock_backstop64 as clock

# ISOLATE2. Baseline flags, then (tick, state, flags, maxerror_us, span_ns)
# from AFTER_EXIT and the first readback. The latter is IMMEDIATE for flags1.
# freq_scaled, phase, queued and baseline net rate are all zero.
SAMPLES = {
    "normal1": (0x40, (10000, 0, 0, 1580884, 36800), (10000, 0, 0, 1581384, 40600)),
    "refplus": (0x2040, (10020, 0, 0, 1607652, 19639), (10000, 0, 0, 1608152, 23200)),
    "flags1": (0x40, (10020, 0, 0, 1539894, 32966), (10000, 5, 0x40, 1539894, 30000)),
}
BOUND = (
    Path(__file__).resolve().parents[1]
    / "tools/experiments/gb202/isolate64/bound5/result.json"
)


def fixture(name, flags, first=0):
    # Optimistic synthetic guards and timings. No claim about actual services.
    base = clock.Baseline(name, "fixture", clock.Rate(10000, 0), True, flags)
    guard = clock.Guard(name, base.boot, "fixture", *([True] * 9))
    rows = []
    for index in range(4):
        t = first + index * 20 * clock.MS
        reading = clock.Reading(
            name,
            base.boot,
            t,
            t,
            t + 100 * clock.NS,
            t,
            base.rate,
            clock.TIME_ERROR,
            flags,
            clock.MAXERROR_US,
            True,
            True,
            True,
        )
        rows.append(clock.Snapshot(guard.generation, reading, 0, 0, True, 20000))
    return base, guard, rows


def project(row, sample):
    tick, state, flags, error, span = sample
    reading = replace(
        row.reading,
        rate=clock.Rate(tick, 0),
        state=state,
        status=flags,
        maxerror_us=error,
    )
    return replace(row, reading=reading, span_ns=span)


class Return6(unittest.TestCase):
    def test_one_bad_readback_even_if_next_is_ideal(self):
        for name, (flags, prior, after) in SAMPLES.items():
            with self.subTest(case=name):
                base, guard, rows = fixture(name, flags)
                # Duplicate the precondition, never the action. Keep d ideal.
                rows[0:2] = [project(r, prior) for r in rows[:2]]
                rows[2] = project(rows[2], after)
                request = clock.rate_request(base, rows[0].reading, rows[1].reading)
                self.assertEqual(
                    request,
                    None
                    if name == "normal1"
                    else {"modes": 0x4002, "tick": 10000, "freq": 0},
                )
                # flags1 was outside the mask. Grant even an ideal rate receipt
                # in the projection to isolate the independent timedated veto.
                error = (
                    "stale-timedated-sync" if name == "flags1" else "stale-kernel-sync"
                )
                with self.assertRaisesRegex(clock.Blocked, f"^{error}$"):
                    clock.review(
                        base,
                        guard,
                        tuple(rows),
                        write_confirmed=request is not None,
                        now_boot_ns=80 * clock.MS,
                    )

    def test_external_deadline_even_with_ideal_kernel(self):
        cases = json.loads(BOUND.read_bytes())
        # BOOTTIME deltas from FIRST in the two closed CLOCKBOUND5 runs.
        # A late decision alone does not identify either observation.
        observed = {
            "fresh": (None, 1_303_441_421),
            "stall": (1_260_287_866, 1_305_048_836),
        }
        self.assertEqual([row["case"] for row in cases], list(observed))
        for row in cases:
            name = row["case"]
            first = row["first_ns"]
            delivery = row["from_first_ns"]["delivered"]
            decision = row["external_ns"]
            with self.subTest(case=name):
                base, guard, rows = fixture(name, 0x2040, first)
                expiry = first + 1_300_000_000
                self.assertEqual(expiry, row["deadline_ns"])
                age = decision - first
                self.assertEqual((delivery, age), observed[name])
                self.assertEqual(age, row["from_first_ns"]["decision"])
                self.assertEqual(expiry - decision, row["margin_ns"])
                self.assertIs(row["accepted"], False)
                self.assertEqual((row["observed_resets"], row["audit_writes"]), (1, 0))
                if name == "fresh":
                    self.assertIsNone(delivery)
                else:
                    self.assertGreater(delivery, 0)
                    self.assertLess(first + delivery, expiry)
                self.assertGreater(decision, expiry)

                # Isolate age only. These rows do not reconstruct a missing message.
                check = partial(
                    clock.review, base, guard, tuple(rows), write_confirmed=False
                )
                result = check(now_boot_ns=expiry - 1)
                self.assertTrue(result.unresolved)
                self.assertFalse(
                    result.gpu_ok
                    or result.synchronized
                    or result.old_verified
                    or result.full_rollback
                )
                for now in (expiry, decision):
                    with self.assertRaisesRegex(clock.Blocked, "^expired$"):
                        check(now_boot_ns=now)
