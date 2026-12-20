"""Mutate guest logs in memory. Semantic tests run below the SHA-256 manifest."""
import os
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aggregate as a
import verify_guard


class Fast(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.logs = a.read_logs(Path(os.environ["RESUME12_LOGS"]))
        cls.summary = a.aggregate(cls.logs)
        cls.rows = {r["unit"]: r for r in cls.summary["guests"]}

    def parse(self, unit, data):
        return a.review.verify(data, auth2=a.profile(unit))

    def test_pinned_outcomes(self):
        self.assertEqual(self.summary["timely_resets"], [1209, 1211, 1214, 1215])
        self.assertEqual(self.summary["late_resets"], [1212, 1216])
        self.assertEqual(self.summary["fixture_mismatch"], [1216])
        self.assertEqual(self.rows[1210]["residual_freq_scaled"], 16653)
        self.assertFalse(self.rows[1210]["accepted"])
        self.assertTrue(self.rows[1213]["accepted"])
        for unit, r in self.rows.items():
            for sample in r["slopes"].values():
                lo, hi = sample["ppm_interval"]
                self.assertLessEqual(lo, r["maxslewrate_ppm"])
                self.assertGreaterEqual(hi, r["maxslewrate_ppm"])
                self.assertLess(hi, 20000)
                self.assertEqual(sample["tick_us"], 10198 if unit < 1213 else 10200)
            if r["observed_resets"]:
                self.assertEqual(r["age_from_first_stop_ns"], r["external_ns"] - r["read_stops_ns"][0])
                self.assertEqual(r["accepted"], r["margin_from_first_stop_ns"] > 0)

    def test_brake_elapsed_both_directions(self):
        path = Path(os.environ["RESUME12_LOGS"]) / "labguard/logs/units1220.log"
        text = path.read_text()
        verify_guard.verify(text.splitlines(), 1220)
        for raw in (1, 1200000000):
            changed = re.sub(r"(BRAKE [^\n]*? raw=)\d+", lambda m: m[1] + str(raw), text)
            self.assertNotEqual(changed, text)
            with self.assertRaises(ValueError):
                verify_guard.verify(changed.splitlines(), 1220)

    def test_boot_witness_out_of_order(self):
        path = Path(os.environ["RESUME12_LOGS"]) / "labguard/logs/units1222.log"
        rows = path.read_text().splitlines()
        verify_guard.verify(rows, 1222)
        boot, = (r for r in rows if r.startswith("BOOT "))
        rows.remove(boot)
        for changed in ([boot] + rows, rows + [boot]):
            with self.assertRaises(ValueError):
                verify_guard.verify(changed, 1222)

    def test_digest_and_unit_set(self):
        for unit in self.logs:
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                a.aggregate({**self.logs, unit: self.logs[unit] + b"\n"})
        with self.assertRaises(ValueError):
            a.aggregate({k: v for k, v in self.logs.items() if k != 1216})

    def test_earliest_read_strict(self):
        row = self.rows[1209]
        deadline = row["read_stops_ns"][0] + a.review.TTL
        for ns in (deadline - 1, deadline, deadline + 1):
            replacement = (f'EXTERNAL decision={ns} age_ns={ns-row["first_ns"]} '
                           f'margin_ns={row["deadline_ns"]-ns} accepted=1 effects_seen=1')
            raw = re.sub(rb"EXTERNAL [^\r\n]+", replacement.encode(), self.logs[1209])
            if ns < deadline:
                self.assertEqual(self.parse(1209, raw)["margin_from_first_stop_ns"], 1)
            else:
                with self.assertRaisesRegex(ValueError, "first READS"):
                    self.parse(1209, raw)

    def test_mutations(self):
        edits = [
            (1209, "tick=10000 freq_scaled=0", "tick=10001 freq_scaled=0"),
            (1209, "state=5 flags=0x40", "state=0 flags=0x0"),
            (1209, "phase=0", "phase=1"),
            (1209, "queue_us=0", "queue_us=1"),
            (1209, "maxerror_us=16000000", "maxerror_us=15999999"),
            (1209, "raw_min=2016187677", "raw_min=1999999999"),
            (1209, "raw_max=2016220684", "raw_max=2016187676"),
            (1209, "high=1296977791", "high=1297977791"),
            (1210, "freq_scaled=16653", "freq_scaled=0"),
            (1210, "writes=0", "writes=1"),
            (1211, "SLOPE no_source", "SLOPE active"),
            (1211, "modes=0x5016", "modes=0x6016"),
            (1212, "retry=0", "retry=1"),
            (1212, "accepted=0", "accepted=1"),
            (1213, "masked=6", "masked=5"),
            (1213, "STOP qclock=success", "STOP qclock=uncertain"),
            (1214, "low=1308753920", "low=1308753919"),
            (1214, "net_scaled=1308753920", "net_scaled=1308753919"),
            (1214, "tick=10200 freq=-1966080", "tick=10200 freq=-1966079"),
            (1214, "AFTER_RETURN tick=10000", "AFTER_RETURN tick=10001"),
            (1215, "raw_min=3001314592", "raw_min=2999999999"),
            (1216, "SYNC later b false", "SYNC later b true"),
            (1216, "READS n=15", "READS n=14"),
        ]
        for unit, old, new in edits:
            with self.subTest(unit=unit, old=old):
                raw = self.logs[unit].replace(old.encode(), new.encode(), 1)
                self.assertNotEqual(raw, self.logs[unit])
                with self.assertRaises(ValueError):
                    self.parse(unit, raw)


if __name__ == "__main__":
    unittest.main()
