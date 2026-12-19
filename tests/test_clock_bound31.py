"""Synthetic fixed-point timestamps. No live transport, clock or filesystem."""

import json
import unittest

from tools.clock_bound31 import BOUND_FIELDS, NS, probe_pair


def sample(x=500_000_000, y=None, b=1_000_000, v=400_000_000, age=None, **changes):
    z = 1_700_000_000 * NS

    def stamp(t):
        return z + t, 10 * NS + t, 42 * NS + t

    def ntp(t):
        return ((z + 2208988800 * NS + t) * 2**32 + NS - 1) // NS

    r = {
        "send": stamp(0),
        "posted": stamp(b),
        "read": stamp(v + 1 if age is None else age),
        "n2": ntp(x),
        "n3": ntp(x if y is None else y),
        "t4": z + v,
        "stratum": 2,
        "li": 0,
        "ver": 4,
        "nonce_ok": True,
        "delay": 0,
        "disp": 0,
    }
    return r | changes


class TestBounds(unittest.TestCase):
    def pair(self, *samples):
        self.events = []
        self.saved = []
        source = iter(samples)

        def acquire(r, checks):
            self.events.append("read")
            item = next(source)
            if isinstance(item, Exception):
                checks["received"] = False
                raise item
            r.update(item)

        def save(index, audit):
            self.events.append(index)
            self.saved.append(json.loads(json.dumps(audit)))

        return probe_pair(acquire, save, self.events.append)

    def rejected(self, row):
        with self.assertRaises(AssertionError):
            self.pair(row)
        self.assertEqual(self.events, ["read", 1])
        self.assertFalse(self.saved[0]["accepted"])
        return self.saved[0]

    def test_outer_edges_inclusive(self):
        for x, delta, field, check in (
            (996_999_999, 1, "hi_ns", "upper_ok"),
            (-597_000_000, -1, "lo_ns", "lower_ok"),
        ):
            with self.subTest(field=field):
                rows, last = self.pair(sample(x), sample(x))
                self.assertEqual(last, 10 * NS)
                self.assertEqual(rows[0][field], NS * delta)
                self.assertEqual(set(rows[0]), set(BOUND_FIELDS))
                failed = self.rejected(sample(x + delta))
                self.assertEqual(failed[field], (NS + 1) * delta)
                self.assertTrue(failed["valid"])
                self.assertFalse(failed["checks"][check])

    def test_zero_on_either_edge_and_inside(self):
        for x in (403_000_000, -3_000_001, 200_000_000):
            a = self.rejected(sample(x))
            self.assertTrue(a["includes_zero"])
            self.assertEqual(
                [k for k, v in a["checks"].items() if not v], ["sign_known"]
            )
            self.assertEqual(a["uncertainty_ns"], 203_000_001)
            self.assertEqual(a["reserve_ns"], 3_000_000)
        for x in (403_000_001, -3_000_002):
            self.pair(sample(x), sample(x))

    def test_inner_edge_and_late_post(self):
        exact = sample(y=899_000_000)
        self.pair(exact, exact)
        a = self.saved[0]
        self.assertEqual(a["center_low_ns"], a["lo_ns"])
        a = self.rejected(sample(y=899_000_001))
        self.assertEqual(a["center_low_ns"], a["lo_ns"] - 1)
        self.assertEqual(a["slack_ns"], -1)
        self.assertEqual([k for k, v in a["checks"].items() if not v], ["lo_le_c"])
        a = self.rejected(sample(600_000_000, 750_000_000, b=300_000_000))
        self.assertEqual(
            [a[k] for k in ("lo_ns", "center_low_ns", "center_high_ns", "hi_ns")],
            [347_000_000, 322_000_000, 478_000_001, 603_000_001],
        )

    def test_strict_overlap(self):
        a = sample(450_000_000)
        self.pair(a, sample(856_000_000))
        self.assertEqual(self.saved[1]["overlap_ns"], 1)
        for gap in (0, 1):
            with self.assertRaises(AssertionError):
                self.pair(a, sample(856_000_001 + gap))
            self.assertTrue(all(x["accepted"] for x in self.saved))
            self.assertEqual(self.saved[1]["overlap_ns"], -gap)
            self.assertFalse(self.saved[1]["overlap_ok"])

    def test_second_refused_after_first_saved(self):
        with self.assertRaises(AssertionError):
            self.pair(sample(), sample(200_000_000))
        self.assertEqual(self.events, ["read", 1, 2.15, "read", 2])
        self.assertTrue(self.saved[0]["accepted"])
        self.assertFalse(self.saved[1]["accepted"])
        self.assertTrue(self.saved[1]["includes_zero"])

    def test_multiple_failures_remain_visible(self):
        a = self.rejected(sample(x=996_999_999, y=1_396_999_999, disp=1))
        self.assertFalse(a["checks"]["upper_ok"])
        self.assertFalse(a["checks"]["lo_le_c"])
        self.assertEqual(a["reserve_ns"], 3_015_259)

    def test_age_rtt_and_clock_domains(self):
        ok = sample(v=460_000_000, age=1_299_999_999)
        self.pair(ok, ok)
        for r, field in [
            (sample(age=1_300_000_000), "read_age"),
            (sample(v=460_000_001), "rtt"),
        ]:
            a = self.rejected(r)
            self.assertFalse(a["valid"])
            self.assertIsNotNone(a["lo_ns"])
            self.assertFalse(a["checks"][field])
        for i, delta, field in [
            (0, 3_000_000, "read_wall"),
            (2, 1_000_000, "read_boot"),
        ]:
            r = sample()
            v = list(r["read"])
            v[i] += delta
            r["read"] = v
            a = self.rejected(r)
            self.assertFalse(a["valid"])
            self.assertFalse(a["checks"][field])
            self.assertIsNone(a["lo_ns"])

    def test_invalid_source_metadata(self):
        for key, value in (
            ("nonce_ok", False),
            ("ver", 3),
            ("li", 1),
            ("stratum", 15),
            ("stratum", 0),
            ("delay", -1),
            ("disp", -1),
        ):
            a = self.rejected(sample(**{key: value}))
            self.assertFalse(a["valid"])
            self.assertIsNone(a["lo_ns"])

    def test_timeout_and_no_raw_material(self):
        with self.assertRaises(TimeoutError):
            self.pair(TimeoutError("secret"))
        self.assertEqual(self.events, ["read", 1])
        self.assertFalse(self.saved[0]["valid"])
        self.assertIsNone(self.saved[0]["sample_ns"])
        self.assertNotIn("secret", json.dumps(self.saved))
        raw = sample(packet=b"secret", identity="secret")
        self.pair(raw, raw)
        encoded = json.dumps(self.saved)
        self.assertNotIn("secret", encoded)
        for t in (raw["n2"], raw["n3"], raw["t4"], *raw["send"]):
            self.assertNotIn(str(t), encoded)

    def test_store_failure_stops_pair(self):
        def fail(*args):
            raise OSError("no space")

        with self.assertRaises(OSError):
            probe_pair(lambda r, checks: r.update(sample()), fail, self.fail)

    def test_partial_failures_keep_measured_fields_and_reason(self):
        for stage, error in (
            ("send", OSError(101, "private destination")),
            ("receive", TimeoutError("private endpoint")),
            ("decode", AssertionError("private contents")),
        ):
            with self.subTest(stage=stage):
                saved = []

                def acquire(r, checks, stage=stage, error=error):
                    raw = sample()
                    r["send"] = raw["send"]
                    checks.update(sent=False, received=False)
                    if stage != "send":
                        r["posted"] = raw["posted"]
                        checks["sent"] = True
                    if stage == "decode":
                        r["read"] = raw["read"]
                        checks.update(received=True, echo=False)
                    raise error

                with self.assertRaises(type(error)):
                    probe_pair(
                        acquire,
                        lambda i, row, saved=saved: saved.append(row),
                        self.fail,
                    )
                (row,) = saved
                self.assertEqual(row["stage"], stage)
                self.assertEqual(row["index"], 1)
                self.assertEqual(row["error"], type(error).__name__)
                self.assertGreaterEqual(row["elapsed_ns"], 0)
                self.assertIsNone(row["lo_ns"])
                self.assertFalse(row["accepted"])
                self.assertNotIn("private", json.dumps(row))
                if stage == "send":
                    self.assertEqual(row["errno"], 101)
                    self.assertEqual(row["failed_checks"], ["sent"])
                    self.assertIsNone(row["posted_ns"])
                else:
                    self.assertEqual(row["posted_ns"], 1_000_000)
                    key = "received" if stage == "receive" else "echo"
                    self.assertEqual(row["failed_checks"], [key])
                if stage == "decode":
                    self.assertEqual(row["age_ns"], 400_000_001)

    def test_multiple_numeric_causes_and_pair_failure(self):
        a = self.rejected(sample(x=996_999_999, y=1_396_999_999, disp=1))
        self.assertEqual(a["stage"], "limits")
        self.assertEqual(set(a["failed_checks"]), {"upper_ok", "lo_le_c"})
        self.assertEqual(a["root_dispersion_q16"], 1)
        self.assertEqual(a["read_wall_gap_ns"], 0)
        self.assertEqual(a["posted_boot_gap_ns"], 0)
        with self.assertRaises(AssertionError):
            self.pair(sample(450_000_000), sample(856_000_001))
        a, b = self.saved
        self.assertEqual((a["stage"], b["stage"]), ("complete", "overlap"))
        self.assertTrue(b["accepted"])
        self.assertEqual(b["index"], 2)
        self.assertEqual(b["overlap_ns"], 0)
        self.assertEqual(b["failed_checks"], ["overlap_ok"])
