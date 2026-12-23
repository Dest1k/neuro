"""Deterministic first-failure and real-thread race checks using only CPU fixtures."""
from dataclasses import fields
from pathlib import Path
from threading import Barrier, Thread
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from failure import AlreadyFailed, FirstFailure, GapError, LIMIT_NS, OrderError, Witness

PREVIOUS = 1_000_000_000
INTERVALS = (41_571_680, 602_668, 59_350_304)
ROW_AT = PREVIOUS + INTERVALS[0]
PREVIOUS_AT = ROW_AT - INTERVALS[2]


def gap_witness(observer=None):
    def read(_):
        begin = PREVIOUS + INTERVALS[0]
        end = begin + INTERVALS[1]
        return ROW_AT, begin, end
    return Witness(read, previous_end=PREVIOUS, previous_at=PREVIOUS_AT, observer=observer)


def fresh_witness(observer=None):
    row_at = PREVIOUS_AT + LIMIT_NS - 1
    def read(_):
        return row_at, row_at - 100_000, row_at
    return Witness(read, previous_end=PREVIOUS, previous_at=PREVIOUS_AT, observer=observer)


class FailureRetention(unittest.TestCase):
    def test_watcher_gap_precedes_client_terminal_observation(self):
        witness = gap_witness()
        with self.assertRaises(GapError):
            witness.step("watcher")
        first = witness.first_failure
        self.assertEqual(first.origin, "watcher")
        self.assertEqual(first.code, "strict_gap")
        self.assertEqual(first.intervals_ns, INTERVALS)
        self.assertEqual(first.read_id, 1)
        with self.assertRaises(AlreadyFailed):
            witness.step("client", "body")
        self.assertEqual(witness.reads, 1)
        self.assertIs(witness.first_failure, first)

    def test_client_failure_is_not_relabelled_as_watcher_cause(self):
        witness = gap_witness()
        with self.assertRaises(GapError):
            witness.step("client", "body")
        with self.assertRaises(AlreadyFailed):
            witness.step("watcher")
        self.assertEqual(witness.first_failure.origin, "client")
        self.assertEqual(witness.first_failure.event, "body")
        self.assertEqual(witness.reads, 1)

    def test_real_thread_race_has_one_primary_and_one_terminal_result(self):
        for _ in range(40):
            witness = gap_witness()
            barrier = Barrier(2)
            errors = {}

            def run(origin):
                barrier.wait()
                try:
                    witness.step(origin, "body" if origin == "client" else None)
                except BaseException as exc:
                    errors[origin] = exc

            threads = [Thread(target=run, args=(origin,)) for origin in ("watcher", "client")]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            self.assertEqual({type(exc) for exc in errors.values()}, {GapError, AlreadyFailed})
            primary = next(origin for origin, exc in errors.items() if type(exc) is GapError)
            self.assertEqual(witness.first_failure.origin, primary)
            self.assertEqual(witness.reads, 1)

    def test_gap_boundary_and_successful_observe(self):
        calls = []
        witness = gap_witness(lambda: calls.append("observe"))
        fresh = fresh_witness(lambda: calls.append("fresh"))
        self.assertEqual(fresh.step("client", "body"), "body")
        self.assertIsNone(fresh.first_failure)
        exact = fresh_witness()
        exact.last_at -= 1
        with self.assertRaises(GapError):
            exact.step("watcher")
        with self.assertRaises(GapError):
            witness.step("watcher")
        self.assertEqual(calls, ["fresh"])

    def test_failure_record_does_not_retain_exception_or_payload(self):
        secret = "synthetic request payload that must not be retained"
        def fail(_):
            raise RuntimeError(secret)
        witness = Witness(fail, previous_end=PREVIOUS, previous_at=PREVIOUS)
        with self.assertRaisesRegex(RuntimeError, "synthetic request payload"):
            witness.step("client", "body")
        first = witness.first_failure
        self.assertEqual(first.code, "read_error")
        self.assertIsNone(first.intervals_ns)
        self.assertNotIn(secret, repr(first))
        self.assertEqual({field.name for field in fields(FirstFailure)},
                         {"origin", "phase", "event", "code", "read_id", "intervals_ns"})
        with self.assertRaises(AlreadyFailed):
            witness.step("watcher")
        self.assertEqual(witness.reads, 1)

    def test_observer_exception_has_its_own_stage(self):
        for exception in (RuntimeError("observer failed"), GapError("observer failed")):
            def observer(exc=exception):
                raise exc
            witness = fresh_witness(observer)
            with self.assertRaises(type(exception)):
                witness.step("client", "body")
            self.assertEqual(witness.first_failure.code, "observe_error")
            self.assertEqual(witness.reads, 1)

    def test_non_increasing_observations_are_rejected(self):
        for gap in (0, -1):
            row_at = PREVIOUS_AT + gap
            def read(_, row_at=row_at):
                return row_at, row_at, row_at + 100_000
            witness = Witness(read, previous_end=900_000_000, previous_at=PREVIOUS_AT)
            with self.assertRaises(OrderError):
                witness.step("watcher")
            self.assertEqual(witness.first_failure.code, "ordering_error")
        def repeated_begin(_):
            return PREVIOUS, PREVIOUS, PREVIOUS + 100_000
        witness = Witness(repeated_begin, previous_end=PREVIOUS, previous_at=PREVIOUS_AT)
        with self.assertRaises(OrderError):
            witness.step("watcher")
        self.assertEqual(witness.first_failure.code, "ordering_error")

    def test_unaccounted_time_is_not_attributed_to_a_cause(self):
        witness = gap_witness()
        with self.assertRaises(GapError):
            witness.step("watcher")
        wait, duration, stamp_gap = witness.first_failure.intervals_ns
        self.assertLess(wait, LIMIT_NS)
        self.assertLess(duration, LIMIT_NS)
        self.assertGreaterEqual(stamp_gap, LIMIT_NS)
        self.assertEqual(stamp_gap - wait - duration, 17_175_956)


if __name__ == "__main__":
    unittest.main()
