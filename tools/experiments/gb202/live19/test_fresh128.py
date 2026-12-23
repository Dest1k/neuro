"""CPU-only four-rank freshness and actual-publication checks for FRESH128."""

from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from fresh128 import Fresh128Observation, resume_fresh128

RANKS = ("0", "1", "2", "3")
VERSION = (4, 6)


class Fixture:
    def __init__(self, *, observation=None, revisions=None, deliveries=None,
                 ranks=None, clear=True, clocks=(100, 110, 120),
                 publish_result=True, permit_calls=1):
        self.observation = observation or self.sample()
        self.revisions = list(revisions or [VERSION, VERSION])
        self.deliveries = list(deliveries or [True, True])
        self.ranks = list(RANKS) if ranks is None else list(ranks)
        self.clear = clear
        self.clocks = iter(clocks)
        self.publish_result = publish_result
        self.expected_permit_calls = permit_calls
        self.calls = {"observe": 0, "publish": 0, "permit": 0}

    def sample(self, **changes):
        fields = dict(fresh_since_ns=100, engine_idle=True,
                      isolation_ok=True, hardware_ok=True, ranks=RANKS)
        fields.update(changes)
        return Fresh128Observation(**fields)

    def revision(self):
        return self.revisions.pop(0) if len(self.revisions) > 1 else self.revisions[0]

    def delivered(self):
        return self.deliveries.pop(0) if len(self.deliveries) > 1 else self.deliveries[0]

    def observe(self):
        self.calls["observe"] += 1
        return self.observation

    def publish(self, permit):
        self.calls["publish"] += 1
        result = True
        for _ in range(self.expected_permit_calls):
            result = permit() and result
        self.calls["permit"] = self.expected_permit_calls
        return self.publish_result and result

    def run(self):
        return resume_fresh128(
            version=VERSION, observe=self.observe, delivered=self.delivered,
            revision=self.revision, ranks=lambda: tuple(self.ranks),
            no_old_grant=lambda: self.clear,
            clock=lambda: next(self.clocks), publish=self.publish)


class Fresh128Tests(unittest.TestCase):
    def test_one_shared_observation_and_one_actual_grant(self):
        fixture = Fixture()
        self.assertTrue(fixture.run())
        self.assertEqual(fixture.calls, {"observe": 1, "publish": 1, "permit": 1})

    def test_revision_change_at_actual_publication_blocks_grant(self):
        fixture = Fixture(revisions=[VERSION, (4, 7)])
        self.assertFalse(fixture.run())
        self.assertEqual(fixture.calls["permit"], 1)
        self.assertEqual(fixture.calls["observe"], 1)

    def test_last_callback_exact_fresh26_boundary_blocks_grant(self):
        fixture = Fixture(clocks=(100, 110, 180_000_100))
        self.assertFalse(fixture.run())
        self.assertEqual(fixture.calls["permit"], 1)

    def test_one_nanosecond_inside_boundary_is_accepted(self):
        fixture = Fixture(clocks=(100, 110, 180_000_099))
        self.assertTrue(fixture.run())

    def test_old_stored_observation_is_rejected_before_publish(self):
        fixture = Fixture(observation=Fixture().sample(fresh_since_ns=0),
                          clocks=(180_000_000, 180_000_001, 180_000_002))
        self.assertFalse(fixture.run())
        self.assertEqual(fixture.calls["publish"], 0)

    def test_delivery_loss_and_old_grant_block_grant(self):
        for deliveries, clear in (([True, False], True), ([True, True], False)):
            with self.subTest(deliveries=deliveries, clear=clear):
                fixture = Fixture(deliveries=deliveries, clear=clear)
                self.assertFalse(fixture.run())
                self.assertEqual(fixture.calls["permit"], 1)

    def test_rank_failure_at_observation_or_publication_blocks_grant(self):
        for ranks in (("0", "1", "2"), RANKS[:3], ("0", "1", "2", "4")):
            with self.subTest(ranks=ranks):
                fixture = Fixture(observation=Fixture().sample(ranks=RANKS), ranks=ranks)
                self.assertFalse(fixture.run())
        fixture = Fixture(observation=Fixture().sample(ranks=RANKS[:3]))
        self.assertFalse(fixture.run())
        self.assertEqual(fixture.calls["publish"], 0)

    def test_missing_engine_isolation_or_hardware_evidence_blocks_grant(self):
        for field in ("engine_idle", "isolation_ok", "hardware_ok"):
            with self.subTest(field=field):
                fixture = Fixture(observation=Fixture().sample(**{field: False}))
                self.assertFalse(fixture.run())
                self.assertEqual(fixture.calls["publish"], 0)

    def test_future_or_invalid_observation_is_rejected(self):
        for observation in (Fixture().sample(fresh_since_ns=101),
                            Fixture().sample(fresh_since_ns=121), object()):
            with self.subTest(observation=observation):
                fixture = Fixture(observation=observation)
                self.assertFalse(fixture.run())
                self.assertEqual(fixture.calls["publish"], 0)
        fixture = Fixture(deliveries=[False, False])
        self.assertFalse(fixture.run())
        self.assertEqual(fixture.calls, {"observe": 0, "publish": 0, "permit": 0})

    def test_publication_without_permit_or_second_permit_is_rejected(self):
        for calls in (0, 2):
            with self.subTest(calls=calls):
                fixture = Fixture(permit_calls=calls)
                self.assertFalse(fixture.run())
                self.assertEqual(fixture.calls["publish"], 1)

    def test_failed_publication_result_is_not_success(self):
        fixture = Fixture(publish_result=False)
        self.assertFalse(fixture.run())
        self.assertEqual(fixture.calls, {"observe": 1, "publish": 1, "permit": 1})

    def test_nonmonotonic_clock_fails_closed(self):
        fixture = Fixture(clocks=(110, 100, 120))
        with self.assertRaises(ValueError):
            fixture.run()
        self.assertEqual(fixture.calls["publish"], 0)

    def test_callback_failure_is_not_retried(self):
        fixture = Fixture()
        fixture.observe = lambda: (_ for _ in ()).throw(RuntimeError("read failed"))
        with self.assertRaisesRegex(RuntimeError, "read failed"):
            fixture.run()
        self.assertEqual(fixture.calls["publish"], 0)


if __name__ == "__main__":
    unittest.main()
