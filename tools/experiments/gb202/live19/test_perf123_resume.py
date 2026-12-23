"""CPU-only tests for the isolated PERF123 resume transaction."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from perf123_resume import FreshObservation, resume_after_delivery


class ResumeTests(unittest.TestCase):
    def run_transaction(self, *, observations=(), revisions=(7, 7, 7),
                        deliveries=(True, True, True), clocks=(10, 20, 30),
                        publish_result=True):
        calls = {"observe": 0, "publish": 0, "revision": 0}
        delivery_calls = {"count": 0}

        def delivered():
            index = delivery_calls["count"]
            delivery_calls["count"] += 1
            return deliveries[min(index, len(deliveries) - 1)]

        def revision():
            index = min(calls["revision"], len(revisions) - 1)
            calls["revision"] += 1
            return revisions[index]

        def observe():
            index = calls["observe"]
            calls["observe"] += 1
            if index >= len(observations):
                raise AssertionError("unexpected duplicate observation")
            sample = observations[index]
            if isinstance(sample, BaseException):
                raise sample
            return sample

        def publish():
            calls["publish"] += 1
            return publish_result

        times = iter(clocks)
        result = resume_after_delivery(
            delivered=delivered, revision=revision, observe=observe,
            publish=publish, clock=lambda: next(times))
        return result, calls

    def sample(self, **changes):
        fields = dict(fresh_since_ns=10, engine_idle=True,
                      isolation_ok=True, hardware_ok=True)
        fields.update(changes)
        return FreshObservation(**fields)

    def test_one_post_delivery_observation_covers_settlement_and_resume(self):
        result, calls = self.run_transaction(observations=(self.sample(),),
                                             clocks=(10, 166_906_020, 166_906_030))
        self.assertTrue(result)
        self.assertEqual(calls, {"observe": 1, "publish": 1, "revision": 3})

    def test_delivery_is_required_before_reading(self):
        result, calls = self.run_transaction(deliveries=(False, False, False))
        self.assertFalse(result)
        self.assertEqual((calls["observe"], calls["publish"]), (0, 0))

    def test_delivery_loss_after_observation_blocks_grant(self):
        result, calls = self.run_transaction(observations=(self.sample(),),
                                             deliveries=(True, False, False))
        self.assertFalse(result)
        self.assertEqual((calls["observe"], calls["publish"]), (1, 0))

    def test_new_demand_revision_blocks_grant(self):
        result, calls = self.run_transaction(observations=(self.sample(),),
                                             revisions=(7, 8, 8))
        self.assertFalse(result)
        self.assertEqual((calls["observe"], calls["publish"]), (1, 0))

    def test_last_moment_delivery_and_revision_changes_block_grant(self):
        result, calls = self.run_transaction(observations=(self.sample(),),
                                             revisions=(7, 7, 8))
        self.assertFalse(result)
        self.assertEqual(calls["publish"], 0)
        result, calls = self.run_transaction(observations=(self.sample(),),
                                             deliveries=(True, True, False))
        self.assertFalse(result)
        self.assertEqual(calls["publish"], 0)

    def test_each_required_branch_is_fail_closed(self):
        for field in ("engine_idle", "isolation_ok", "hardware_ok"):
            with self.subTest(field=field):
                result, calls = self.run_transaction(
                    observations=(self.sample(**{field: False}),))
                self.assertFalse(result)
                self.assertEqual((calls["observe"], calls["publish"]), (1, 0))

    def test_stale_and_future_observations_are_rejected(self):
        for sample in (self.sample(fresh_since_ns=0),
                       self.sample(fresh_since_ns=21)):
            with self.subTest(sample=sample):
                result, calls = self.run_transaction(observations=(sample,))
                self.assertFalse(result)
                self.assertEqual((calls["observe"], calls["publish"]), (1, 0))

    def test_freshness_boundary_is_strict(self):
        result, calls = self.run_transaction(observations=(self.sample(),),
                                             clocks=(10, 20, 250_000_009))
        self.assertTrue(result)
        result, calls = self.run_transaction(observations=(self.sample(),),
                                             clocks=(10, 20, 250_000_010))
        self.assertFalse(result)
        self.assertEqual(calls["publish"], 0)

    def test_callback_failures_do_not_publish_or_retry(self):
        with self.assertRaisesRegex(RuntimeError, "read failed"):
            self.run_transaction(observations=(RuntimeError("read failed"),))
        with self.assertRaises(ValueError):
            self.run_transaction(observations=(self.sample(),), clocks=(20, 10))
        with self.assertRaises(StopIteration):
            self.run_transaction(observations=(self.sample(),), clocks=(10, 20))

    def test_publication_result_is_explicit(self):
        result, calls = self.run_transaction(observations=(self.sample(),),
                                             publish_result=False)
        self.assertFalse(result)
        self.assertEqual((calls["observe"], calls["publish"]), (1, 1))

    def test_invalid_observation_and_revision_do_not_publish(self):
        result, calls = self.run_transaction(observations=(object(),))
        self.assertFalse(result)
        self.assertEqual(calls["publish"], 0)
        with self.assertRaises(ValueError):
            self.run_transaction(observations=(self.sample(),), revisions=(-1,))


if __name__ == "__main__":
    unittest.main()
