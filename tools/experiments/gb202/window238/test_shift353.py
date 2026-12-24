# SPDX-License-Identifier: MIT
"""Fixed probe cost versus a full inspection at the same absolute phase."""
from itertools import product
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import test_oneshot349_replay as replay

MS, D = replay.MS, replay.D
C, P = 2*MS, MS
EARLY, DURING, LATE = MS, 5*MS//2, 4*MS


def expected(arrivals):
    """A zero denotes a row already present at the first snapshot."""
    initial = 12 + 3*arrivals.count(0)
    changed = arrivals[0] <= C
    ready = max(arrivals) <= C + P
    probe = 3 + 3*changed
    snapshot = 12 + 3*sum(t <= C + P for t in arrivals)
    final = 24
    u = initial + probe + changed*snapshot + (not (changed and ready))*final
    s = initial + snapshot + (not ready)*final
    return (C+P if changed and ready else D, u), (C+P if ready else D, s)


class Model(unittest.TestCase):
    def test_equal_or_earlier_for_all_four_rank_phases(self):
        earlier = 0
        for arrivals in product((EARLY, DURING, LATE), repeat=4):
            (tu, bu), (ts, bs) = expected(arrivals)
            self.assertLessEqual(ts, tu)
            earlier += ts < tu
            saved = 12 + 3*sum(t <= C + P for t in arrivals) if arrivals[0] > C else 0
            read = 6 if arrivals[0] <= C else 3
            self.assertEqual(bs-bu, saved-read-24*(ts < tu))
        self.assertEqual(earlier, 8)

    def test_same_change_rate_opposite_savings(self):
        # Only rank zero stalls. The other three already have two rows each.
        def delta(at):
            (tu, bu), (ts, bs) = expected((at, 0, 0, 0))
            self.assertEqual((tu, bu, ts, bs), {
                EARLY: (3*MS, 51, 3*MS, 45),
                DURING: (5*MS, 48, 3*MS, 45),
                LATE: (5*MS, 48, 5*MS, 66),
            }[at])
            return bs-bu
        self.assertEqual(delta(EARLY) + delta(LATE), 12)
        self.assertEqual(delta(EARLY) + delta(DURING), -9)


@unittest.skipUnless(replay.REPO, "set WINDOW238_ONESHOT349 to the research checkout")
class Pinned(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        replay.Replay.setUpClass()
        cls.driver = replay.Replay()

    def compare(self, arrivals, *, late_s=0, full=0):
        lag = tuple(i for i, t in enumerate(arrivals) if t)
        events = tuple((t, i, b"11\n") for i, t in enumerate(arrivals) if t)
        results = []
        for mode, phase, late in (("probe", C, 0), ("full", C+P, late_s)):
            trace = replay.Trace(events, probe=P, lag=lag, full=full, late=late)
            status, end, _, size = self.driver.run_trace(trace, mode, check=phase)
            self.assertEqual(status, "ready")
            results.append((end, size))
        return tuple(results)

    def test_grid_matches_pinned_callbacks(self):
        for arrivals in product((EARLY, DURING, LATE), repeat=4):
            with self.subTest(arrivals=arrivals):
                self.assertEqual(self.compare(arrivals), expected(arrivals))

    def test_one_lagging_rank(self):
        for at in (EARLY, DURING, LATE):
            times = (at, 0, 0, 0)
            self.assertEqual(self.compare(times), expected(times))

    def test_shift_is_not_robust_to_oversleep(self):
        self.assertEqual(self.compare((EARLY, 0, 0, 0), late_s=1), ((3*MS, 51), (D, 45)))

    def test_positive_cost_when_both_finish_early(self):
        self.assertEqual(self.compare((EARLY, 0, 0, 0), full=1),
                         ((3*MS+1, 51), (3*MS+1, 45)))
