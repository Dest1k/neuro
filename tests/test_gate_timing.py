"""Gate decisions at nanosecond boundaries with a controlled monotonic clock."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from inference_control import Policy, RequestGate

MS = 1_000_000
ORIGINS = (0, 4_000 * MS, 65_536_000 * MS, 600_000_000 * MS, 2**60 + 17)


def sample(running=0, **changes):
    values = {
        "running": running,
        "waiting": 0,
        "prefill": False,
        "decoding": running > 0,
        "ttft_ms": None,
        "itl_ms": 5 if running else None,
        "kv_fraction": 0.1,
    }
    return SimpleNamespace(**(values | changes))


class GateTiming(unittest.TestCase):
    def begin(self, base, *, decode=False):
        self.base = self.now = base
        self.gate = RequestGate(
            lambda *_: None,
            Policy(itl_ms=10, ttft_ms=20),
            decode=decode,
            clock=lambda: self.now,
        )

    def at(self, ns, running=0, **changes):
        self.now = self.base + ns
        return self.gate.observe(
            lambda: sample(running, **changes), raise_on_error=True
        )

    def test_idle_age_and_continuity_are_different_boundaries(self):
        for base in ORIGINS:
            for delta in (-1, 0, 1):
                with self.subTest(base=base, delta=delta, case="idle"):
                    self.begin(base)
                    self.at(0)
                    self.at(175 * MS)
                    self.assertEqual(
                        self.at(350 * MS + delta).permille, 1000 if delta >= 0 else 0
                    )
                with self.subTest(base=base, delta=delta, case="gap"):
                    self.begin(base)
                    self.at(0)
                    for offset in (350 * MS + delta, 360 * MS, 530 * MS):
                        self.assertEqual(
                            self.at(offset).permille,
                            0 if delta >= 0 or offset < 350 * MS else 1000,
                        )
                    self.assertEqual(self.at(700 * MS + delta).permille, 1000)

    def test_cadence_after_confirmed_end(self):
        for base in ORIGINS:
            for tick, phase, first in ((50, 0, 350), (60, 0, 360), (60, 30, 390)):
                with self.subTest(base=base, tick=tick, phase=phase):
                    self.begin(base)
                    (ticket,) = self.gate.arrive()
                    self.gate.end(ticket)
                    polls = list(range(phase, first + 1, tick))
                    self.assertEqual(
                        [self.at(t * MS).permille for t in polls],
                        [0] * (len(polls) - 1) + [1000],
                    )

    def test_two_payloads_need_decode_opt_in_and_observed_headroom(self):
        # Omit the decode flag in the first two cases to exercise the
        # constructor default even when both uploads are complete.
        for options, limit, observed, probe in (
            ({}, None, 5, False),
            ({}, 10, 5, False),
            ({"decode": True}, None, 5, False),
            ({"decode": True}, 10, None, False),
            ({"decode": True}, 10, 10, False),
            ({"decode": True}, 10, 5, True),
        ):
            with self.subTest(options=options, limit=limit, observed=observed):
                sent = []
                now = 0
                gate = RequestGate(
                    lambda action, *_: sent.append(action.permille),
                    Policy(itl_ms=limit), clock=lambda: now, **options,
                )
                for ticket in gate.arrive(2):
                    gate.payload(ticket)
                for now in (0, 150 * MS):
                    gate.observe(lambda: sample(2, itl_ms=observed), raise_on_error=True)
                self.assertEqual(sent[:2], [0, 0])
                self.assertEqual(len(sent), 3)
                if probe:
                    self.assertTrue(0 < sent[-1] < 1000)
                else:
                    self.assertEqual(sent[-1], 0)
                now += MS
                gate.observe(lambda: sample(2, itl_ms=None), raise_on_error=True)
                self.assertEqual(sent[3:], [0])

    def test_decode_continuity_cooldown_and_probe_step(self):
        for base in ORIGINS:
            with self.subTest(base=base):
                self.begin(base, decode=True)
                (ticket,) = self.gate.arrive()
                self.gate.payload(ticket)
                self.assertEqual(self.at(0, 1).reason, "arrival")
                self.assertEqual(self.at(150 * MS - 1, 1).permille, 0)
                first = self.at(150 * MS, 1).permille
                self.assertGreater(first, 0)
                self.assertEqual(self.at(270 * MS - 1, 1).permille, first)
                self.assertGreater(self.at(270 * MS, 1).permille, first)
                self.assertEqual(self.at(620 * MS, 1).reason, "cooldown")
                self.assertEqual(self.at(770 * MS - 1, 1).permille, 0)
                self.assertGreater(self.at(770 * MS, 1).permille, 0)

    def test_penalty_survives_changed_cohort_and_reset(self):
        for base in ORIGINS:
            for penalty_ms, late in ((2000, {"ttft_ms": 21}), (3000, {"itl_ms": 10})):
                with self.subTest(base=base, penalty=penalty_ms):
                    self.begin(base, decode=True)
                    (old,) = self.gate.arrive()
                    self.gate.payload(old)
                    self.at(0, 1)
                    self.assertGreater(self.at(160 * MS, 1).permille, 0)

                    def crossing(old=old, late=late):
                        self.gate.end(old)
                        return sample(1, **late)

                    self.assertEqual(self.gate.observe(crossing).reason, "superseded")
                    (new,) = self.gate.arrive()
                    self.gate.payload(new)
                    for t in range(180, 160 + penalty_ms, 200):
                        self.assertEqual(self.at(t * MS, 1).permille, 0)
                    end = (160 + penalty_ms) * MS
                    self.assertEqual(self.at(end - 1, 1).permille, 0)
                    self.assertGreater(self.at(end, 1).permille, 0)

    def test_strict_release_and_scrape_age(self):
        for base in ORIGINS:
            with self.subTest(base=base):
                self.begin(base)
                self.gate.arrive()
                for ms in range(0, 3001, 200):
                    self.assertFalse(self.at(ms * MS).release)
                self.assertTrue(self.at(3000 * MS + 1).release)
                for age in (200 * MS - 1, 200 * MS):
                    self.begin(base)

                    def finish(age=age):
                        self.now += age
                        return sample()

                    self.assertEqual(
                        self.gate.observe(finish).reason,
                        "signal-error" if age == 200 * MS else "idle-check",
                    )

    def test_seconds_adapter(self):
        for origin in (4, 65_536, 600_000):
            with self.subTest(origin=origin):
                policy = Policy()
                decisions = [
                    policy.update(now=origin + t, **vars(sample())).permille
                    for t in (0, 0.175, 0.35, 0.7, 0.71)
                ]
                self.assertEqual(decisions, [0, 0, 1000, 0, 0])


if __name__ == "__main__":
    unittest.main()
