"""Synthetic sample boundaries and telemetry. No device or system clock changes."""
import unittest

import test_analyze_gb202_probe as fixture
from experiments.gb202 import telemetry


WALL = 1_800_000_000
BASE = 1_000_000_000
OFFSET = WALL * 10**9 - BASE


def localize(rows):
    for row in rows:
        if row["type"] == "device":
            row["sample_clock"] = "CLOCK_MONOTONIC"
        elif row["type"] == "sample":
            for edge in ("start", "end"):
                row[edge + "_monotonic_ns"] = row.pop(edge + "_unix_ns") - OFFSET
    return rows


def bounds(rows, wall=WALL, base=BASE, end=2**63 - 1):
    device, = (r for r in rows if r["type"] == "device")
    samples = [r for r in rows if r["type"] == "sample"]
    return telemetry.sample_bounds(device, samples, (wall, base), end)


class ProbeClockTests(unittest.TestCase):
    def test_same_event_metrics_across_clocks(self):
        for make, mode in ((fixture.synthetic, {}), (fixture.synthetic_ptxas, {"ptxas_pair": True}),
                           (fixture.synthetic_stripe, {"stripe_pair": True})):
            with self.subTest(mode=mode):
                def report(rows):
                    return fixture.probe.analyze(fixture.stream(rows), pairs=3, reps=16, sms=188, **mode)

                self.assertEqual(report(make()), report(localize(make())))

    def test_local_telemetry_ignores_wall_adjustment(self):
        expected = bounds(fixture.synthetic())
        rows = localize(fixture.synthetic())
        for wall in (WALL, WALL - 3600, WALL + 3600):
            self.assertEqual(bounds(rows, wall=wall), expected)
        with self.assertRaises(ValueError):
            bounds(rows, base=expected[0][0] + 1)
        with self.assertRaises(ValueError):
            bounds(rows, end=expected[1][-1] - 1)

    def test_reject_unknown_mixed_or_invalid_stamps(self):
        def malformed():
            rows = localize(fixture.synthetic())
            device = next(r for r in rows if r["type"] == "device")
            for clock in (None, "CLOCK_BOOTTIME", "CLOCK_REALTIME"):
                device["sample_clock"] = clock
                yield rows
            del device["sample_clock"]
            yield rows
            rows = fixture.synthetic()
            rows[-2] = localize(fixture.synthetic())[-2]
            yield rows
            rows = localize(fixture.synthetic())
            rows[-2] = fixture.synthetic()[-2]
            yield rows
            rows = localize(fixture.synthetic())
            rows[-2]["start_unix_ns"] = 1
            yield rows
            rows = localize(fixture.synthetic())
            rows[-2]["sample_clock"] = "CLOCK_REALTIME"
            yield rows
            for stamp in (False, 1.5, 0, 2**63):
                rows = localize(fixture.synthetic())
                rows[-2]["end_monotonic_ns"] = stamp
                yield rows
            rows = localize(fixture.synthetic())
            rows[-2]["start_monotonic_ns"] = rows[-3]["end_monotonic_ns"] - 1
            yield rows

        for index, rows in enumerate(malformed()):
            with self.subTest(case=index):
                for check in (bounds, fixture.analyze):
                    with self.assertRaises(ValueError):
                        check(rows)
