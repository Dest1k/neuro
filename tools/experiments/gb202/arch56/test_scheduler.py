# SPDX-License-Identifier: MIT
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from scheduler import AdaptiveDispatch, UnknownOutcome, source_extension_points

ROOT = Path(__file__).resolve().parents[4]


class AdaptiveDispatchTests(unittest.TestCase):
    def test_full_batches_preserve_series_and_attempt_identity(self):
        dispatch = AdaptiveDispatch(batch_limit=32)
        for _ in range(4):
            dispatch.step()
        self.assertEqual(dispatch.next_attempt, 128)
        self.assertIsNone(dispatch.step())
        self.assertEqual(dispatch.consumed, list(range(128)))
        self.assertEqual([b.first for b in dispatch.history], [0, 32, 64, 96])
        self.assertEqual([b.first for b in dispatch.history if b.start_us == 0], [0])
        self.assertEqual(dispatch.process_restarts, 0)

    def test_dispatch_chunks_do_not_change_series_boundaries(self):
        for limit in (1, 2, 4, 8, 16, 32):
            with self.subTest(limit=limit):
                dispatch = AdaptiveDispatch(batch_limit=limit, total=128, series_boundary_us=10)
                while dispatch.next_attempt < dispatch.total:
                    dispatch.step()
                self.assertEqual(dispatch.consumed, list(range(128)))
                self.assertEqual(dispatch.history[-1].last, 127)
                self.assertEqual(dispatch.boundaries, [0, 64])
                self.assertEqual(dispatch.process_restarts, 0)

    def test_series_remainder_and_runtime_limit_change(self):
        thirds = AdaptiveDispatch(batch_limit=3)
        for _ in range(22):
            thirds.step()
        self.assertEqual((thirds.history[-2].first, thirds.history[-2].last), (60, 62))
        self.assertEqual((thirds.history[-1].first, thirds.history[-1].last), (63, 63))
        following = thirds.step()
        self.assertEqual((following.first, following.last), (64, 66))
        self.assertEqual(thirds.boundaries, [0, 64])

        wide = AdaptiveDispatch(batch_limit=24)
        wide.step()
        wide.step()
        third = wide.step()
        self.assertEqual((third.first, third.last), (48, 63))
        following = wide.step()
        self.assertEqual((following.first, following.last), (64, 87))
        self.assertEqual(wide.boundaries, [0, 64])

        changed = AdaptiveDispatch(batch_limit=8)
        changed.step()
        changed.set_batch_limit(32)
        changed.step()
        crossing = changed.step()
        self.assertEqual((crossing.first, crossing.last), (40, 63))
        following = changed.step()
        self.assertEqual((following.first, following.last), (64, 95))
        self.assertEqual(changed.boundaries, [0, 64])

    def test_yield_finishes_current_batch_then_pauses(self):
        dispatch = AdaptiveDispatch(batch_limit=32, per_attempt_us=100, series_boundary_us=0)
        first = dispatch.step()
        dispatch.request_yield(first.start_us + 50)
        self.assertEqual(dispatch.last_yield_latency_us, first.end_us - first.start_us - 50)
        self.assertIsNone(dispatch.step())
        self.assertEqual(dispatch.next_attempt, 32)
        dispatch.resume()
        second = dispatch.step()
        self.assertEqual(second.first, 32)
        self.assertEqual(dispatch.consumed, list(range(64)))
        self.assertEqual(dispatch.process_restarts, 0)

    def test_yield_before_first_batch_blocks_start(self):
        dispatch = AdaptiveDispatch()
        dispatch.request_yield(0)
        self.assertIsNone(dispatch.step())
        self.assertEqual(dispatch.history, [])
        self.assertEqual(dispatch.last_yield_latency_us, 0)

    def test_unknown_outcome_is_not_replayed(self):
        dispatch = AdaptiveDispatch(batch_limit=4, total=12)
        dispatch.step()
        dispatch.fail_unknown()
        with self.assertRaises(UnknownOutcome):
            dispatch.step()
        dispatch.reconcile()
        following = dispatch.step()
        self.assertEqual(following.first, 4)
        self.assertEqual(dispatch.consumed, list(range(8)))
        self.assertEqual(dispatch.history[-1].last, 7)

    def test_latency_bound_is_sensitivity_not_measurement(self):
        def worst(limit):
            dispatch = AdaptiveDispatch(batch_limit=limit, total=64)
            dispatch.request_yield(0)
            self.assertIsNone(dispatch.step())
            dispatch.resume()
            batch = dispatch.step()
            return batch.end_us - batch.start_us

        self.assertLessEqual(worst(1), worst(32))
        self.assertAlmostEqual(worst(1), 114.832 + 2420.842)

    def test_actual_extension_points(self):
        self.assertEqual(source_extension_points(ROOT), {
            "dynamic_count": True,
            "remaining_series": True,
            "queue_capacity": True,
            "batch_entry": True,
            "series_close": True,
            "fixed_series_encoding": True,
            "native_limit_32": True,
            "cuda_guard": True,
            "coordinator_guard": True,
        })

    def test_invalid_calls(self):
        with self.assertRaises(ValueError):
            AdaptiveDispatch(batch_limit=0)
        with self.assertRaises(ValueError):
            AdaptiveDispatch(batch_limit=33)
        dispatch = AdaptiveDispatch()
        with self.assertRaises(ValueError):
            dispatch.set_batch_limit(0)
        with self.assertRaises(ValueError):
            dispatch.set_batch_limit(33)
        with self.assertRaises(ValueError):
            dispatch.request_yield(-1)
        with self.assertRaises(ValueError):
            dispatch.fail_unknown()


if __name__ == "__main__":
    unittest.main(verbosity=2)
