"""EXIT13. Relative monotonic timestamps only. No driver or service access."""
from dataclasses import dataclass, replace
import unittest


@dataclass(frozen=True)
class StopTrace:
    # Times in ns from the journal entry for Stopping in this invocation.
    start: int
    snapshot: int
    end: int
    inactive: int
    stopped: int
    calls: tuple

    def compare(self):
        """Compare recorded events. Do not equate log timestamps to PID exit."""
        marks = (self.start, self.snapshot, self.end, self.inactive, self.stopped)
        if any(type(t) is not int for t in marks):
            raise ValueError("noninteger timestamp")
        if not (0 <= self.start <= self.snapshot <= self.end
                and 0 <= self.inactive <= self.stopped):
            raise ValueError("reversed timestamps")
        slots = {0, 5, 6, 11, 12, 17, 18, 23}
        if len(self.calls) != len(slots) or {i for i, _, _ in self.calls} != slots:
            raise ValueError("expected one memory and process interval per card")
        for slot, lo, hi in self.calls:
            if (any(type(t) is not int for t in (slot, lo, hi))
                    or not self.start <= lo <= self.snapshot < hi <= self.end):
                raise ValueError("call not outstanding at the first snapshot")
        earliest_end = min(hi for _, _, hi in self.calls)
        latest_end = max(hi for _, _, hi in self.calls)
        common = earliest_end - max(lo for _, lo, _ in self.calls)
        return dict(overlap=common,
                    snapshot_to_inactive=self.inactive - self.snapshot,
                    last_to_inactive=self.inactive - latest_end,
                    last_to_stopped=self.stopped - latest_end,
                    end_to_stopped=self.stopped - self.end)


A37 = StopTrace(
    start=404751273, snapshot=597470386, end=718440786,
    inactive=718194000, stopped=718969000,
    calls=(
        (0, 405939449, 703806640),
        (5, 406123978, 718162100),
        (6, 404916978, 703281273),
        (11, 405131213, 704768062),
        (12, 405519758, 703475149),
        (17, 405778526, 707916598),
        (18, 405239646, 703661118),
        (23, 405453474, 706906562),
    ),
)


class ExitTiming(unittest.TestCase):
    def test_recorded_order(self):
        self.assertEqual(A37.compare(), dict(
            overlap=297157295, snapshot_to_inactive=120723614,
            last_to_inactive=31900, last_to_stopped=806900, end_to_stopped=528214))
        self.assertGreater(A37.end, A37.inactive)

    def test_negative_differences_are_preserved(self):
        different = replace(A37, inactive=700000000, stopped=705000000)
        self.assertLess(different.compare()["last_to_stopped"], 0)

    def test_reject_missing_duplicate_or_open_call(self):
        for calls in (A37.calls[:-1], A37.calls[:-1] + A37.calls[:1],
                      A37.calls[:-1] + ((23, A37.start, -1),)):
            with self.assertRaises(ValueError):
                replace(A37, calls=calls).compare()

    def test_reject_wrong_cycle_or_reversed_log(self):
        for trace in (replace(A37, snapshot=A37.end),
                      replace(A37, inactive=A37.stopped + 1),
                      replace(A37, start=True)):
            with self.assertRaises(ValueError):
                trace.compare()


if __name__ == "__main__":
    unittest.main()
