"""Pure synthetic examples for fastmath. No clocks are read or set."""

from dataclasses import replace
from fractions import Fraction as F
import runpy
import unittest
from pathlib import Path

math = runpy.run_path(str(Path(__file__).with_name("fastmath.py")))
Rate, Change, Stamp, Range, Blocked = (math[k] for k in ("Rate", "Change", "Stamp", "Range", "Blocked"))
projected, recommend, verify, baseline, window = (
    math[k] for k in ("projected", "recommend", "verify", "baseline", "return_window")
)
CAP, TTL, MS, SCALE = (math[k] for k in ("CAP", "TTL", "MS", "SCALE"))
SECOND = 10**9
ZERO = Rate(10000, 0)
FAST = Rate(10198, -10 * SCALE)
FIXED = Range(0, 0)


def stamp(raw=0, gain=0, rate=ZERO, span=1000):
    m = SECOND + raw + gain
    return Stamp("synthetic", m, m, m + 10**15, SECOND + raw, span, rate, True)


def review(a, b, events=(), **kw):
    args = dict(complete=True, kernel_error_ppm=0)
    args.update(kw)
    return verify(a, b, events, **args)


class Arithmetic(unittest.TestCase):
    def test_zero_drift_budget_on_both_scales(self):
        # Illustrative coldmeter interval, not a persistent baseline guarantee.
        base = Range(F(-503, 1000), F(542, 1000))
        maximum = CAP + (1 + F(CAP, 10**6)) * base.low
        self.assertEqual(maximum - 19970, F(2948694, 100000))
        relative = math["relative"]
        self.assertEqual(relative(Range(19970, maximum), base).high, CAP)
        self.assertGreater(relative(Range(19970, CAP), base).high, CAP)

    def test_driver_roundoff_and_previous_tick(self):
        self.assertEqual(FAST.ppm(), 19790)
        self.assertEqual(Rate(10197, 90 * SCALE).ppm(), FAST.ppm())
        self.assertEqual(Rate(10199, -110 * SCALE).ppm(), FAST.ppm())
        self.assertEqual(Rate(9999, 1).ppm(), -100 + F(1, SCALE))

    def test_input_types(self):
        for rate in (Rate(True, 0), Rate(9000, 0.1), Rate(11001, 0),
                     Rate(10000, 500 * SCALE + 1)):
            with self.assertRaises(Blocked):
                rate.ppm()
        for u in (-1, 0.0, False, None, 30000):
            with self.assertRaises(Blocked):
                recommend(u)

    def test_drift_endpoints(self):
        actual, rel = projected(19898, 0)
        self.assertEqual(actual.high, F("19999.9898") + F(1, SCALE))
        self.assertLess(actual.high, CAP)
        self.assertGreater(rel.high, 20102)
        self.assertGreater(projected(19898, F("0.011"))[0].high, CAP)
        self.assertGreater(projected(19899, 0)[0].high, CAP)
        self.assertLess(projected(19790, 6)[1].absolute(), CAP)

    def test_integer_frontier(self):
        for u, limit in ((0, 19796), (1, 19795), (6, 19790), (7, 19789),
                         (20, 19776), (46, 19750), (100, 19696)):
            self.assertEqual(recommend(u), limit)
            self.assertLessEqual(max(x.absolute() for x in projected(limit, u)), CAP)
            self.assertGreater(max(x.absolute() for x in projected(limit + 1, u)), CAP)
        self.assertEqual(recommend(0, FIXED), 19898)
        self.assertEqual(recommend(6, FIXED), 19892)
        with self.assertRaises(Blocked):
            recommend(0, Range(-101, 0))

    def test_true_effect_relative_to_start(self):
        a, b = stamp(rate=FAST), stamp(SECOND, 19790000, FAST)
        base = Range(-100, -100)
        measured = review(a, b, base=base)
        self.assertLess(measured.extra_ns.low, 19890000)
        self.assertGreater(measured.extra_ns.high, 19890000)
        ideal = F(19890 * 1000000, 999900)
        self.assertLess(measured.relative_ppm.low, ideal)
        self.assertGreater(measured.relative_ppm.high, ideal)

    def test_measured_baseline(self):
        b = Rate(10000, 50 * SCALE)
        base = baseline(stamp(rate=b), stamp(SECOND, 50000, b),
                        complete=True, kernel_error_ppm=0)
        self.assertTrue(48 < base.low < 50 < base.high < 52)
        with self.assertRaisesRegex(Blocked, "baseline not established"):
            baseline(stamp(rate=FAST), stamp(SECOND, 19790000, FAST),
                     complete=True, kernel_error_ppm=0)


class Continuity(unittest.TestCase):
    def setUp(self):
        self.a = stamp(rate=FAST)
        self.b = stamp(SECOND, 19790000, FAST)

    def test_positive_and_negative_step_suspension(self):
        for field in ("real", "uptime", "raw", "mono"):
            for sign in (-1, 1):
                mutated = replace(self.b, **{field: getattr(self.b, field) + sign * MS})
                with self.assertRaises(Blocked):
                    review(self.a, mutated)

    def test_step_cancelled_even_at_uniform_endpoints(self):
        with self.assertRaisesRegex(Blocked, "step guard"):
            review(self.a, replace(self.b, step_guard_ok=False))

    def test_missing_evidence(self):
        with self.assertRaisesRegex(Blocked, "history"):
            review(self.a, self.b, complete=False)
        for k, v in (("span", 500000), ("boot", "new"), ("raw", self.a.raw),
                     ("mono", self.a.mono), ("uptime", -1), ("rate", ZERO)):
            with self.assertRaises(Blocked):
                review(self.a, replace(self.b, **{k: v}))

    def test_relative_cap_independent_of_raw(self):
        high = Rate(10199, 50 * SCALE)
        a, b = stamp(rate=high), stamp(SECOND, 19950000, high)
        review(a, b, base=FIXED)
        with self.assertRaisesRegex(Blocked, "baseline cap"):
            review(a, b, base=Range(-100, -100))

    def test_positive_and_negative_measured_excess(self):
        for sign in (1, -1):
            with self.assertRaisesRegex(Blocked, "measured RAW cap"):
                review(stamp(), stamp(SECOND, sign * 20000001), base=FIXED)

    def test_uncertainty_is_not_slack(self):
        near = Rate(10200, -1 * SCALE)
        with self.assertRaisesRegex(Blocked, "RAW cap or uncertainty"):
            review(stamp(rate=near), stamp(SECOND, 19999000, near), base=FIXED)
        review(stamp(rate=near), stamp(2 * SECOND, 39998000, near), base=FIXED)

    def test_hidden_jump_beneath_global_cap(self):
        with self.assertRaisesRegex(Blocked, "history inconsistent"):
            review(stamp(), stamp(SECOND, 500000))

    def test_known_change_integrates_both_rates(self):
        at = SECOND // 2
        event = Change(at - 10000, at + 10000, FAST)
        got = review(stamp(), stamp(SECOND, 9895000, FAST), (event,))
        self.assertLess(got.predicted_gain_ns.low, 9895000)
        self.assertGreater(got.predicted_gain_ns.high, 9895000)
        with self.assertRaisesRegex(Blocked, "history inconsistent"):
            review(stamp(), self.b, (event,))

    def test_brief_overspeed_hidden_by_average(self):
        high = Rate(10200, 1)
        events = (Change(1, 1, high), Change(1000, 1000, ZERO))
        with self.assertRaisesRegex(Blocked, "instantaneous RAW"):
            review(stamp(), stamp(SECOND, 20), events, base=FIXED)
        high = Rate(10199, 10 * SCALE)
        events = (Change(1, 1, high), Change(1000, 1000, ZERO))
        with self.assertRaisesRegex(Blocked, "instantaneous baseline"):
            review(stamp(), stamp(SECOND, 20), events)

    def test_transition_uncertainty_and_order(self):
        with self.assertRaisesRegex(Blocked, "unresolved frequency"):
            review(stamp(), stamp(SECOND, 9895000, FAST),
                   (Change(1, SECOND - 3, FAST),))
        with self.assertRaisesRegex(Blocked, "transition order"):
            review(stamp(), stamp(SECOND), (Change(10, 20, FAST), Change(20, 25, ZERO)))

    def test_zero_endpoint_gain_detects_unexplained_round_trip(self):
        events = (Change(MS, MS, FAST), Change(2 * MS, 2 * MS, ZERO))
        with self.assertRaisesRegex(Blocked, "history inconsistent"):
            review(stamp(), stamp(SECOND), events)
        review(stamp(), stamp(SECOND, 19790), events)

    def test_real_clock_vs_monotonic_bracket(self):
        altered = replace(self.b, real=self.b.real + 1005)
        with self.assertRaisesRegex(Blocked, "acquisition bracket"):
            review(self.a, altered)

    def test_unreliable_kernel_bound(self):
        with self.assertRaisesRegex(Blocked, "instantaneous baseline"):
            review(self.a, self.b, kernel_error_ppm=110)
        with self.assertRaisesRegex(Blocked, "error bound"):
            review(self.a, self.b, kernel_error_ppm=None)


class Deadlines(unittest.TestCase):
    def setUp(self):
        self.origin = stamp().uptime
        self.readings = tuple(stamp(i * MS) for i in range(4))

    def test_no_extension(self):
        for m in (TTL, TTL + 1):
            with self.assertRaisesRegex(Blocked, "expired"):
                window(self.readings, stamp(m), older_boot_deadline_ns=self.origin + 2 * TTL)
        window(self.readings, stamp(TTL - 3000), older_boot_deadline_ns=self.origin + TTL)

    def test_brackets_straddling_deadline(self):
        with self.assertRaisesRegex(Blocked, "expired"):
            window(self.readings, stamp(TTL - 1), older_boot_deadline_ns=self.origin + 2 * TTL)
        # Exact boundary of the independent BOOTTIME cutoff with an odd width.
        finish = stamp(SECOND, span=1001)
        cutoff = finish.uptime + finish.span + math["RES"]
        with self.assertRaisesRegex(Blocked, "earlier deadline"):
            window(self.readings, finish, older_boot_deadline_ns=cutoff)
        window(self.readings, finish, older_boot_deadline_ns=cutoff + 1)

    def test_raw_width_in_slow_clock_domain(self):
        # The 2000 ns combined bracket is longer in RAW at -2 percent.
        for remaining in (2044, 2045):
            decision = stamp(TTL - remaining, -MS)
            if remaining == 2044:
                with self.assertRaisesRegex(Blocked, "expired"):
                    window(self.readings, decision, older_boot_deadline_ns=self.origin + TTL)
            else:
                window(self.readings, decision, older_boot_deadline_ns=self.origin + TTL)

    def test_earlier_external_cutoff(self):
        with self.assertRaisesRegex(Blocked, "earlier deadline"):
            window(self.readings, stamp(SECOND), older_boot_deadline_ns=self.origin + SECOND)

    def test_accelerated_clocks_expire_first(self):
        # 1.28 s RAW, 1.3053312 s monotonic. No rescaling of the deadline.
        def fast(t):
            return stamp(t, t * 19790 // 1000000, FAST)
        readings = tuple(fast(i * MS) for i in range(4))
        with self.assertRaisesRegex(Blocked, "expired"):
            window(readings, fast(1280 * MS), older_boot_deadline_ns=self.origin + 2 * TTL)

    def test_earlier_raw_cutoff(self):
        with self.assertRaisesRegex(Blocked, "expired"):
            window(self.readings, stamp(TTL, -MS), older_boot_deadline_ns=self.origin + TTL)

    def test_missing_timestamp_or_restart(self):
        with self.assertRaises(Blocked):
            window(self.readings[1:], stamp(SECOND), older_boot_deadline_ns=self.origin + TTL)
        with self.assertRaises(Blocked):
            window(self.readings, replace(stamp(SECOND), boot="other"),
                   older_boot_deadline_ns=self.origin + TTL)


if __name__ == "__main__":
    unittest.main()
