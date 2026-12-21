"""TRANSITION8. Recorded intervals and a CPU-only diagnostic, in nanoseconds.

No driver or control interface. The old partial and full measurements are
separate. A synthetic parallel schedule is only a necessary timing check.
"""
import unittest
from dataclasses import dataclass

LIMIT = 250_000_000


@dataclass(frozen=True)
class Transition:
    # Each tuple is (begin NV, end NV, end context check), relative to hold.
    prior: tuple
    change: tuple
    following: tuple
    held: int

    def durations(self):
        start, nv_end, end = self.change
        return nv_end-start, end-start, end-self.prior[0], self.following[2]-start


A16 = Transition((315294096, 315495192, 320140533),
                 (417336024, 706096500, 718095703),
                 (815316300, 815530144, 820138880), 1138204434)
A22 = Transition((336887256, 337076380, 341758044),
                 (438976443, 717790688, 723609750),
                 (820841528, 821067464, 825408483), 1152169941)


@dataclass(frozen=True)
class Retirement:
    first_age: int
    partial_cycle: int
    late_age: int
    cycle: int
    peak_call: int

    def budget(self):
        # Age is read before the live snapshot and after the finished one.
        # Both refer to the same previous start. Never equate the read times.
        lower = self.first_age - self.partial_cycle
        upper = self.late_age - self.cycle
        if not (0 < lower <= upper < LIMIT and 0 < self.peak_call <= self.cycle):
            raise ValueError("unbound cycle")
        return LIMIT-upper, LIMIT-lower


A32 = Retirement(256816698, 197332974, 341672792, 281961332, 267968927)
A33 = Retirement(256296661, 195529832, 364904533, 303899845, 289178099)


class Timing:
    """Reject incomplete, crossed and stale intervals. Never issue a grant."""
    def __init__(self):
        self.last = self.end = None
        self.failed = False

    def observe(self, start, end, rows):
        if self.failed:
            raise ValueError("terminal failure")
        self.failed = True
        if type(start) is not int or type(end) is not int or not 0 <= start < end:
            raise ValueError("clock")
        if end-start > LIMIT:
            raise ValueError("cycle")
        if self.last is not None and (start <= self.end or end-self.last > LIMIT):
            raise ValueError("freshness")
        keys = {(card, path) for card in range(4) for path in ("memory", "other")}
        for card, path, lo, hi in rows:
            if not all(type(v) is int for v in (card, lo, hi)):
                raise ValueError("invalid input")
            if (card, path) not in keys or not start <= lo < hi <= end:
                raise ValueError("invalid input")
            keys.remove((card, path))
        if keys:
            raise ValueError("incomplete")
        self.last, self.end = start, end
        self.failed = False


def fixture(start, duration):
    # Synthetic timestamps. Each 'other' interval represents the remaining
    # device checks. No value or liveness is inferred from this fixture.
    return [(card, path, start, start + duration)
            for card in range(4) for path in ("memory", "other")]


class TransitionTest(unittest.TestCase):
    def test_archived_crossings(self):
        self.assertEqual(A16.durations(), (288760476, 300759679, 402801607, 402802856))
        self.assertEqual(A22.durations(), (278814245, 284633307, 386722494, 386432040))
        for trace in (A16, A22):
            self.assertTrue(all(t > LIMIT for t in trace.durations()))
            self.assertLess(trace.following[2], trace.held)
            self.assertGreater(trace.change[2]-trace.prior[2], LIMIT)

    def test_no_sampling_until_held(self):
        for trace in (A16, A22):
            self.assertEqual((trace.held-1)//LIMIT, 4)
            t = Timing()
            t.observe(0, 1, fixture(0, 1))
            with self.assertRaisesRegex(ValueError, "freshness"):
                t.observe(trace.held, trace.held+1, fixture(trace.held, 1))

    def test_same_measured_call_cannot_fit_even_in_parallel(self):
        self.assertEqual(A32.budget(), (190288540, 190516276))
        self.assertEqual(A33.budget(), (188995312, 189233171))
        for trace, gpu in ((A32, 0), (A33, 2)):
            self.assertGreater(trace.peak_call, LIMIT)
            self.assertGreater(trace.peak_call, trace.budget()[1])
            rows = fixture(0, 1)
            rows[2*gpu] = (gpu, "memory", 0, trace.peak_call)
            with self.assertRaisesRegex(ValueError, "cycle"):
                Timing().observe(0, trace.peak_call, rows)

    def test_following_sample_inherits_previous_start(self):
        # A long but valid transition leaves little time for the next sample.
        ms = 1_000_000
        for extra in (0, 1):
            t = Timing()
            t.observe(0, 5*ms, fixture(0, 5*ms))
            t.observe(60*ms, 248*ms, fixture(60*ms, 188*ms))
            start = t.end + 55*ms
            duration = 7*ms + extra
            args = start, start + duration, fixture(start, duration)
            if extra:
                with self.assertRaisesRegex(ValueError, "freshness"):
                    t.observe(*args)
                self.assertEqual(t.last, 60*ms)
            else:
                t.observe(*args)
                self.assertEqual(t.end, 310*ms)

    def test_synthetic_continuous_followup_over_full_hold(self):
        for trace in (A16, A22):
            t = Timing()
            for start in range(0, trace.held+100000000, 100000000):
                t.observe(start, start+15000000, fixture(start, 15000000))
            self.assertGreaterEqual(t.end, trace.held)
            self.assertFalse(t.failed)

    def test_failure_after_prefix_of_old_transition(self):
        for trace in (A16, A22):
            t = Timing()
            t.observe(0, 10000000, fixture(0, 10000000))
            for start in range(100000000, trace.prior[0], 100000000):
                t.observe(start, start+5000000, fixture(start, 5000000))
            lo, _, hi = trace.prior
            t.observe(lo, hi, fixture(lo, hi-lo))
            lo, nv, hi = trace.change
            with self.assertRaisesRegex(ValueError, "cycle"):
                t.observe(lo, hi, fixture(lo, nv-lo))
            self.assertEqual(t.last, trace.prior[0])
            self.assertTrue(t.failed)

    def test_age_edge_and_terminal_failure(self):
        for r in (A32, A33):
            for budget in r.budget():
                start = LIMIT-budget
                for extra in (0, 1):
                    t = Timing()
                    t.observe(0, 1, fixture(0, 1))
                    args = start, LIMIT+extra, fixture(start, budget+extra)
                    if extra:
                        with self.assertRaisesRegex(ValueError, "freshness"):
                            t.observe(*args)
                        self.assertEqual(t.last, 0)
                        with self.assertRaisesRegex(ValueError, "terminal"):
                            t.observe(5, 6, fixture(5, 1))
                    else:
                        t.observe(*args)
                        self.assertEqual(t.end, LIMIT)

    def test_no_cached_missing_duplicate_or_late_results(self):
        rows = fixture(10, 10)
        for bad in [rows[:-1], rows+[rows[0]], fixture(9, 10), fixture(10, 11),
                    [(False, "memory", 10, 20)] + rows[1:]]:
            with self.assertRaises(ValueError):
                Timing().observe(10, 20, bad)

    def test_process_delta_does_not_reproduce_free_memory(self):
        self.assertEqual((6787-5642)*2**20 - 1189085184, 11*2**20)


if __name__ == "__main__":
    unittest.main()
