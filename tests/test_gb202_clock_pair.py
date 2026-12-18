"""One simulated preview per sample. No real clocks, transport or server state."""

import hashlib
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from experiments.gb202 import clock_pair as cp


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":")).encode()


class Contract:
    """Stand-ins for the caller's existing window and PRE validators."""

    @staticmethod
    def window(w):
        if w["event"] != "test" or w["reserve"] - w["stop"] < 150:
            raise ValueError

    @staticmethod
    def pre_ok(pre, w):
        if pre["boot"] != w["boot"] or pre["status"] != {"ready": True}:
            raise ValueError


NS = 10**9
MS = 10**6

J, V = "1" * 32, "2" * 32
BASE = 2_000_000_000
U = MS


class Clock:
    def __init__(self, boot, values):
        # Each event is a pair of monotonic edges around one calendar read.
        self.edges = [[boot, lo, wall, lo + 20, boot] for lo, wall in values]
        self.i = 0

    def take(self, slots):
        i = self.i % 5
        assert i in slots
        self.i += 1
        return self.edges[(self.i - 1) // 5][i]

    def boot(self):
        return self.take([0, 4])

    def mono_ns(self):
        return self.take([1, 3])

    def wall_ns(self):
        return self.take([2])


class Fixture:
    def __init__(self, leg1=300 * MS, leg2=600 * MS, work=100 * MS, shift=12 * NS):
        self.calls = 0
        self.token = "a" * 64
        self.w = {
            "event": "test",
            "envelope": "c" * 64,
            "boot": V,
            "first": BASE - 50,
            "from_j": BASE - 2,
            "to_j": BASE + 30,
            "from_vm": BASE - 22,
            "to_vm": BASE + 30,
            "stop": BASE + 120,
            "reserve": BASE + 270,
        }
        span = leg1 + work + leg2
        self.j = Clock(J, [(100 * NS + t, BASE * NS + t) for t in (0, span, span + MS)])
        self.g = Clock(
            V, [(700 * NS + t, BASE * NS - shift + t) for t in (leg1, leg1 + work)]
        )
        self.c = {
            "ns": U,
            "source": digest(b"synthetic bound only"),
            "operator": [J, 99 * NS, 160 * NS],
            "guest": [V, 699 * NS, 760 * NS],
        }
        self.pin = digest(encode(self.c))
        self.cap = 16 * MS
        self.mutate = lambda x: None
        self.drop = False

    def status(self):
        return {"ready": True}

    def send(self, req, timeout):
        self.calls += 1
        assert self.calls == 1 and timeout == 22 and req[:2] == ("preview", self.token)
        assert self.j.i == 5
        if self.drop:
            raise TimeoutError("synthetic")
        msg = json.loads(
            cp.guest_preview(req, self.w, self.g, self.status, contract=Contract)
        )
        assert self.j.i == 5 and self.g.i == 10
        self.mutate(msg)
        return encode(msg)

    def run(self):
        return cp.observe(
            self.w,
            self.token,
            J,
            self.j,
            self.send,
            self.c,
            self.pin,
            self.cap,
            contract=Contract,
        )

    def budget(self, value):
        self.c["ns"] = value
        self.pin = digest(encode(self.c))


class ClockTests(unittest.TestCase):
    def check(self, f, reason=None, calls=1):
        r = f.run()
        self.assertEqual(f.calls, calls)
        self.assertEqual(r.get("reason"), reason)
        self.assertEqual(r["status"], "indeterminate" if reason else "observed")
        self.assertLessEqual(r.keys(), {"status", "reason", "evidence"})
        return r["evidence"]

    def test_asymmetry_uses_receipt_not_end_of_validation(self):
        a, b = [
            self.check(Fixture(x * MS, y * MS)) for x, y in [(2400, 100), (100, 2400)]
        ]
        self.assertEqual(a["operator"], b["operator"])
        self.assertEqual(a["interval_ns"], [9499 * MS, 12101 * MS])
        self.assertEqual(b["interval_ns"], [11799 * MS, 14401 * MS])
        for e in (a, b):
            self.assertEqual(e["margin_ns"]["active"], 10 * NS - MS)
            self.assertEqual(e["margin_ns"]["remaining_to_stop"], 120 * NS - 2602 * MS)
            self.assertNotIn("status", e)

    def test_exact_timestamp_binding_even_when_float_is_identical(self):
        for changed in (False, True):
            f = Fixture(300 * MS, 7998 * MS)
            f.budget(2 * MS)

            def change(r):
                mark = r["clock"]["mark"]
                mark[2] += 1
                self.assertEqual(r["record"]["t"][0], mark[2] / NS)

            if changed:
                f.mutate = change
            self.check(f, "unpaired" if changed else "outside")

    def test_changed_window_during_validation_does_not_add_reserve(self):
        f = Fixture()
        f.w["stop"] = BASE + 110 + 1 / 64
        f.w["reserve"] = f.w["stop"] + 150
        f.budget(15_625_000)
        wall = f.j.wall_ns

        def change():
            if f.j.i == 12:
                f.w["stop"] += 1
                f.w["reserve"] += 1
            return wall()

        f.j.wall_ns = change
        evidence = self.check(f, "reserve")
        self.assertEqual(evidence["margin_ns"]["recovery"], 0)
        self.assertNotEqual(evidence["window"], digest(encode(f.w)))

    def test_distinct_boot_domains(self):
        f = Fixture()
        for row in f.g.edges:
            row[0] = row[4] = J
        f.w["boot"] = f.c["guest"][0] = J
        f.budget(MS)
        self.check(f, "boot", 0)

    def test_late_validation_includes_uncertainty(self):
        e = self.check(Fixture(2 * MS, MS, shift=19_997_500_000), "edge")
        self.assertEqual(e["interval_ns"][1], 19_999_500_000)
        self.assertEqual(e["operator"][2][2] - e["guest"][1][2] + MS, 20_000_500_000)

    def test_reserve_strict_integer_boundary(self):
        for delta in (-1, 0, 1):
            f = Fixture()
            f.w["stop"] = BASE + 110 + 1 / 64
            f.w["reserve"] = f.w["stop"] + 150
            f.budget(15_625_000 + delta)
            e = self.check(f, None if delta < 0 else "reserve")
            self.assertEqual(e["margin_ns"]["recovery"], -delta)
        f = Fixture()
        f.w["reserve"] -= 1
        self.check(f, "invalid_or_lost", 0)

    def test_foreign_or_mixed_record(self):
        for edit, expected in (
            (lambda r: r.update(op="other"), "foreign"),
            (lambda r: r.update(nonce="f" * 64), "foreign"),
            (lambda r: r["clock"].update(request="e" * 64), "foreign"),
            (lambda r: r["clock"].update(pair="e" * 64), "unpaired"),
            (
                lambda r: r["record"]["t"].__setitem__(1, r["record"]["t"][1] + 1),
                "unpaired",
            ),
            (lambda r: r["record"]["status"].update(ready=False), "invalid_or_lost"),
        ):
            f = Fixture()
            f.mutate = edit
            self.check(f, expected)

    def test_stale_response_at_same_wall_time_and_nonce(self):
        saved = []
        f = Fixture()
        f.mutate = saved.append
        self.check(f)
        other = Fixture()
        for row in other.j.edges:
            row[1] += MS
            row[3] += MS
        other.mutate = lambda r: r.update(saved[0])
        self.check(other, "foreign")

    def test_torn_guest_clock_from_other_request(self):
        saved = []
        f = Fixture(400 * MS, 500 * MS)
        f.token = "b" * 64
        f.mutate = saved.append
        self.check(f)
        other = Fixture()

        def mix(r):
            r["record"] = saved[0]["record"]
            for key in ("entry", "mark"):
                r["clock"][key] = saved[0]["clock"][key]

        other.mutate = mix
        self.check(other, "unpaired")

    def test_no_retry_timeout_duplicate_fields_or_late_reply(self):
        f = Fixture()
        f.drop = True
        self.check(f, "invalid_or_lost")
        self.check(Fixture(11 * NS, 11 * NS), "late")
        f = Fixture()
        send = f.send
        f.send = lambda *args: b'{"op":"preview",' + send(*args)[1:]
        self.check(f, "duplicate")
        for cutoff in (1, 1.0005):
            f = Fixture()
            f.w["to_j"] = f.w["to_vm"] = BASE + cutoff
            self.check(f, "window")

    def test_error_budget_cannot_straddle_preview_cutoff(self):
        for delta in (-1, 0, 1):
            # 300 ms outbound, 100 ms body, 598 ms inbound and 1 ms parse.
            f = Fixture(300 * MS, 598 * MS + delta)
            f.w["to_j"] = f.w["to_vm"] = BASE + 1
            self.check(f, "window_edge" if delta >= 0 else None)
        f = Fixture()
        f.w["from_j"] = BASE
        f.w["from_vm"] = BASE - 20
        self.check(f, "window_edge")

    def test_legacy_float_guard_never_extends_cutoff(self):
        f = Fixture(300 * MS, 599 * MS - 1)
        f.w["to_j"] = f.w["to_vm"] = BASE + 1
        self.assertEqual(f.j.edges[-1][2], (BASE + 1) * NS - 1)
        self.check(f, "window")

    def test_sided_guards(self):
        self.check(Fixture(12 * NS, MS), "outbound")
        self.check(Fixture(MS, 8 * NS), "inbound")
        self.check(Fixture(100 * MS, 100 * MS, shift=200 * MS + 500_000), "outside")

    def test_both_clocks_and_boot_continuity(self):
        for unit in ("j", "g"):
            for delta, reason in [
                (110 * MS, "jump" if unit == "g" else "order"),
                (-10 * MS, "inconsistent"),
            ]:
                f = Fixture()
                getattr(f, unit).edges[1][2] += delta
                self.check(f, reason)
            f = Fixture()
            getattr(f, unit).edges[1][1:4:2] = [1, 21]
            self.check(f, "order")
            f = Fixture()
            getattr(f, unit).edges[0][3] = False
            self.check(f, "stamp", 0 if unit == "j" else 1)
            f = Fixture()
            getattr(f, unit).edges[1][4] = "8" * 32
            self.check(f, "boot")
            f = Fixture()
            row = getattr(f, unit).edges[1]
            row[0] = row[4] = "7" * 32
            self.check(f, "boot")

    def test_independent_budget_and_coverage(self):
        f = Fixture()
        f.c = f.pin = None
        self.check(f, "uncertainty")
        f = Fixture()
        f.c["source"] = "f" * 64
        self.check(f, "uncertainty")
        for v in (None, True, 0, 16 * MS + 1):
            f = Fixture()
            f.budget(v)
            self.check(f, "uncertainty")
        for key, unit in [("operator", "j"), ("guest", "g")]:
            for which in (0, 1, 2):
                f = Fixture()
                edges = getattr(f, unit).edges
                f.c[key][which] = ["d" * 32, edges[0][1] + 1, edges[-1][3] - 1][which]
                f.budget(MS)
                self.check(f, "coverage")

    def test_guest_must_fit_exchange(self):
        f = Fixture()
        for row in f.j.edges[1:]:
            for i in (1, 2, 3):
                row[i] -= 950 * MS
        self.check(f, "inconsistent")

    def test_no_extension_for_changed_window(self):
        f = Fixture()
        wall = f.j.wall_ns

        def change():
            if f.j.i == 12:
                f.w["reserve"] += 1
            return wall()

        f.j.wall_ns = change
        self.check(f, "window_changed")


if __name__ == "__main__":
    unittest.main()
