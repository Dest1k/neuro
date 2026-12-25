# SPDX-License-Identifier: MIT
"""Autonomous fake-adapter tests for the fault-isolated startup488 logger."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from types import SimpleNamespace
from unittest.mock import patch

# The real adapter is supplied by the pinned KIT1 directory on the host.
with patch.dict(sys.modules, {"bridge244": SimpleNamespace(SnapshotAdapter=object)}):
    import startup488


class FakeAdapter:
    def __init__(self, outcomes=(), close_error=None):
        self.outcomes = list(outcomes)
        self.close_error = close_error
        self.record_calls = 0
        self.close_calls = 0
        self.records = []
        self.closed = False

    def record(self, scheduler_stats, iteration_stats, *, engine_idx=0):
        self.record_calls += 1
        self.records.append((scheduler_stats, iteration_stats, engine_idx))
        if self.outcomes:
            outcome = self.outcomes.pop(0)
            if isinstance(outcome, BaseException):
                raise outcome
            return outcome
        return True

    def close(self):
        self.close_calls += 1
        if self.close_error is not None:
            raise self.close_error
        self.closed = True


class FakeFactory:
    def __init__(self, adapter=None, error=None):
        self.adapter = adapter
        self.error = error
        self.calls = []

    def __call__(self, channel, generation, *, engine_index=0):
        self.calls.append((channel, generation, engine_index))
        if self.error is not None:
            raise self.error
        return self.adapter


def make_logger(factory, *, channel="chan", generation=9, engine_index=2):
    return startup488.LazyShadowLogger(
        channel, generation, engine_index=engine_index,
        adapter_factory=factory,
    )


class Startup488Tests(unittest.TestCase):
    def test_initial_names_and_successful_record(self):
        adapter = FakeAdapter(outcomes=[True])
        factory = FakeFactory(adapter)
        logger = make_logger(factory)
        self.assertEqual(logger.channel, "chan")
        self.assertEqual(logger.generation, 9)
        self.assertEqual(logger.engine_index, 2)
        self.assertEqual(logger.status, "declared")
        self.assertEqual(logger.attempts, 0)
        self.assertEqual(logger.published, 0)
        self.assertIsNone(logger._adapter)
        self.assertIs(logger._adapter_factory, factory)
        self.assertEqual(factory.calls, [])

        scheduler = object()
        iteration = object()
        self.assertTrue(logger.record(scheduler, iteration, engine_idx=3))
        self.assertEqual(logger.status, "active")
        self.assertEqual(logger.attempts, 1)
        self.assertEqual(logger.published, 1)
        self.assertEqual(factory.calls, [("chan", 9, 2)])
        self.assertEqual(adapter.records, [(scheduler, iteration, 3)])
        self.assertTrue(logger.record(object(), object()))
        self.assertEqual(logger.attempts, 1)
        self.assertEqual(logger.published, 2)
        self.assertEqual(len(factory.calls), 1)

    def test_standard_factory_failures_disable_without_retry(self):
        cases = (
            (ValueError("bad value"), "invalid_config"),
            (TypeError("bad type"), "invalid_config"),
            (OSError("bind failed"), "unavailable"),
        )
        for error, expected_status in cases:
            with self.subTest(error=type(error).__name__):
                factory = FakeFactory(error=error)
                logger = make_logger(factory)
                self.assertFalse(logger.record(object(), object()))
                self.assertEqual(logger.status, expected_status)
                self.assertEqual(logger.attempts, 1)
                self.assertEqual(logger.published, 0)
                self.assertEqual(len(factory.calls), 1)
                self.assertFalse(logger.record(object(), object()))
                self.assertEqual(logger.status, expected_status)
                self.assertEqual(logger.attempts, 1)
                self.assertEqual(len(factory.calls), 1)

    def test_unexpected_factory_exception_disables_without_retry(self):
        for error in (RuntimeError("adapter bug"), Exception("plain"),
                      ZeroDivisionError("unexpected")):
            with self.subTest(error=type(error).__name__):
                factory = FakeFactory(error=error)
                logger = make_logger(factory)
                self.assertFalse(logger.record(object(), object()))
                self.assertEqual(logger.status, "unavailable")
                self.assertEqual(logger.attempts, 1)
                self.assertEqual(logger.published, 0)
                self.assertEqual(len(factory.calls), 1)
                self.assertFalse(logger.record(object(), object()))
                self.assertEqual(logger.attempts, 1)
                self.assertEqual(len(factory.calls), 1)

    def test_normal_record_false_disables_without_retry(self):
        adapter = FakeAdapter(outcomes=[True, False])
        factory = FakeFactory(adapter)
        logger = make_logger(factory)
        self.assertTrue(logger.record(object(), object()))
        self.assertEqual(logger.published, 1)
        self.assertEqual(logger.status, "active")
        self.assertFalse(logger.record(object(), object()))
        self.assertEqual(logger.status, "lost")
        self.assertEqual(logger.published, 1)
        self.assertEqual(adapter.record_calls, 2)
        self.assertEqual(len(factory.calls), 1)
        self.assertFalse(logger.record(object(), object()))
        self.assertEqual(adapter.record_calls, 2)
        self.assertEqual(len(factory.calls), 1)

    def test_last_part_loss_keeps_already_accepted_publish(self):
        errors = (
            ValueError("record value"), TypeError("record type"),
            OSError("record io"), RuntimeError("record bug"),
            Exception("record plain"), ZeroDivisionError("record arithmetic"),
        )
        for error in errors:
            with self.subTest(error=type(error).__name__):
                adapter = FakeAdapter(outcomes=[True, True, error])
                factory = FakeFactory(adapter)
                logger = make_logger(factory)
                self.assertTrue(logger.record("part-1", object()))
                self.assertTrue(logger.record("part-2", object()))
                self.assertEqual(logger.published, 2)
                self.assertEqual(logger.status, "active")
                self.assertFalse(logger.record("last-part", object()))
                self.assertEqual(logger.status, "lost")
                self.assertEqual(logger.published, 2)
                self.assertEqual(logger.attempts, 1)
                self.assertEqual(adapter.record_calls, 3)
                self.assertEqual(len(factory.calls), 1)
                self.assertFalse(logger.record("after-loss", object()))
                self.assertEqual(adapter.record_calls, 3)
                self.assertEqual(logger.published, 2)
                self.assertEqual(len(factory.calls), 1)

    def test_close_exception_isolated_after_accepted_publish(self):
        errors = (
            RuntimeError("close bug"), OSError("close io"),
            ValueError("close value"), Exception("close plain"),
        )
        for error in errors:
            with self.subTest(error=type(error).__name__):
                adapter = FakeAdapter(outcomes=[True], close_error=error)
                factory = FakeFactory(adapter)
                logger = make_logger(factory)
                self.assertTrue(logger.record(object(), object()))
                self.assertEqual(logger.published, 1)
                self.assertEqual(logger.status, "active")
                logger.close()
                self.assertEqual(logger.status, "closed")
                self.assertEqual(adapter.close_calls, 1)
                self.assertEqual(logger.published, 1)
                logger.close()
                self.assertEqual(adapter.close_calls, 1)
                self.assertFalse(logger.record(object(), object()))
                self.assertEqual(logger.attempts, 1)
                self.assertEqual(len(factory.calls), 1)

    def test_close_without_adapter_and_after_terminal_failure(self):
        factory = FakeFactory(FakeAdapter())
        logger = make_logger(factory)
        logger.close()
        self.assertEqual(logger.status, "closed")
        self.assertEqual(factory.calls, [])
        self.assertFalse(logger.record(object(), object()))
        self.assertEqual(factory.calls, [])

        adapter = FakeAdapter(outcomes=[False])
        factory = FakeFactory(adapter)
        logger = make_logger(factory)
        self.assertFalse(logger.record(object(), object()))
        self.assertEqual(logger.status, "lost")
        logger.close()
        self.assertEqual(adapter.close_calls, 1)
        self.assertEqual(logger.status, "closed")
        self.assertFalse(logger.record(object(), object()))
        self.assertEqual(len(factory.calls), 1)

    def test_system_signals_are_not_hidden(self):
        factory = FakeFactory(error=KeyboardInterrupt("factory"))
        logger = make_logger(factory)
        with self.assertRaises(KeyboardInterrupt):
            logger.record(object(), object())
        self.assertEqual(logger.status, "declared")
        self.assertEqual(logger.attempts, 1)
        self.assertEqual(logger.published, 0)

        adapter = FakeAdapter(outcomes=[SystemExit("record")])
        factory = FakeFactory(adapter)
        logger = make_logger(factory)
        with self.assertRaises(SystemExit):
            logger.record(object(), object())
        self.assertEqual(logger.status, "declared")
        self.assertEqual(logger.published, 0)
        self.assertEqual(adapter.record_calls, 1)

        adapter = FakeAdapter(outcomes=[True],
                              close_error=KeyboardInterrupt("close"))
        factory = FakeFactory(adapter)
        logger = make_logger(factory)
        self.assertTrue(logger.record(object(), object()))
        with self.assertRaises(KeyboardInterrupt):
            logger.close()
        self.assertEqual(logger.status, "active")
        self.assertEqual(logger.published, 1)
        self.assertEqual(adapter.close_calls, 1)


if __name__ == "__main__":
    unittest.main()
