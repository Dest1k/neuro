"""Offline examples of observations while waiting for stock service to return."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from experiments.gb202.deferred_snapshot import deferred_snapshot_error


class DeferredSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.state = dict(engine="ready", miner="paused", unit="deactivating", gen=11,
                          active=True, queued=False, clients=False, paused=True,
                          hold=False, unknown=False)
        self.after = dict(stock_snapshot_match=False, state=self.state)

    def check(self, **edits):
        return deferred_snapshot_error(dict(self.after, **edits),
                                       deferred_generation=10, restored_generation=12)

    def test_return_in_progress(self):
        for gen in (10, 11, 12):
            self.assertIsNone(self.check(state=dict(self.state, gen=gen)))
        for flag in ("paused", "active", "clients", "queued"):
            state = dict(self.state, miner="running", unit="inactive", paused=False, active=False)
            state[flag] = True
            self.assertIsNone(self.check(state=state))

    def test_adapter_error_with_complete_state(self):
        self.assertEqual(self.check(error=True), "interim_read_error")
        for value in (False, None, 0):
            self.assertIsNotNone(self.check(error=value))

    def test_partial_or_mistyped_state(self):
        self.assertEqual(self.check(state={"miner": "paused"}), "interim_incomplete")
        for field in self.state:
            partial = self.state.copy()
            del partial[field]
            self.assertEqual(self.check(state=partial), "interim_incomplete")
        for field in ("unknown", "hold", "active", "clients", "queued", "paused"):
            self.assertEqual(self.check(state=dict(self.state, **{field: 0})), "interim_incomplete")
        for field in ("unit", "engine", "miner"):
            self.assertEqual(self.check(state=dict(self.state, **{field: ""})), "interim_incomplete")

    def test_generation_must_be_consistent(self):
        for gen in (9, 13, True, 11.0, "11"):
            self.assertEqual(self.check(state=dict(self.state, gen=gen)), "interim_generation")

    def test_inconsistent_observation(self):
        for edit in (dict(hold=True), dict(unknown=True), dict(engine="offline"),
                     dict(unit="inactive", active=False, paused=False, miner="running")):
            self.assertEqual(self.check(state=dict(self.state, **edit)), "interim_inconsistent")
        for value in (True, 0, None):
            self.assertEqual(self.check(stock_snapshot_match=value), "interim_inconsistent")


if __name__ == "__main__":
    unittest.main()
