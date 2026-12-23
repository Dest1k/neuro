"""CPU-only FRESH87 state-change and published ORDER86 checks."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fresh87 import FRESH_NS, order86_facts, permit_after_fresh26


def snapshot(**changes):
    row = dict(revision=7, observed_ns=1_000, settled_ns=900, marker_ns=800,
               protected_ns=700, state_sha256="a" * 64, hold_active=True,
               demand_active=False, fault=False)
    row.update(changes)
    return row


class Fresh87(unittest.TestCase):
    def test_one_fresh_recheck_is_enough_for_unchanged_state(self):
        calls = []
        current = snapshot(observed_ns=2_000)

        def read():
            calls.append(1)
            return current

        self.assertTrue(permit_after_fresh26(snapshot(), read, 2_000))
        self.assertEqual(len(calls), 1)

    def test_state_or_revision_change_revokes_before_grant(self):
        for changes in (dict(revision=8), dict(state_sha256="b" * 64),
                        dict(hold_active=False), dict(demand_active=True),
                        dict(fault=True)):
            with self.subTest(changes=changes):
                with self.assertRaises(ValueError):
                    permit_after_fresh26(snapshot(), lambda: snapshot(**changes), 2_000)
        aliased = snapshot()

        def mutate_in_place():
            aliased.update(revision=8, state_sha256="b" * 64, observed_ns=2_000)
            return aliased

        with self.assertRaisesRegex(ValueError, "revision changed"):
            permit_after_fresh26(aliased, mutate_in_place, 2_000)

    def test_freshness_and_evidence_order_are_mandatory(self):
        current = snapshot()
        self.assertTrue(permit_after_fresh26(snapshot(), lambda: current,
                                             1_000 + FRESH_NS))
        with self.assertRaisesRegex(ValueError, "stale"):
            permit_after_fresh26(snapshot(), lambda: current, 1_001 + FRESH_NS)
        with self.assertRaisesRegex(ValueError, "evidence after observation"):
            permit_after_fresh26(snapshot(), lambda: snapshot(settled_ns=3_000), 3_000)
        with self.assertRaisesRegex(ValueError, "old or future recheck"):
            permit_after_fresh26(snapshot(observed_ns=2_000), lambda: snapshot(), 2_000)

    def test_order86_separates_fresh_duration_from_unmeasured_branches(self):
        path = Path(__file__).resolve().parents[4] / "docs/gb202-scale26-order86-20261223.json"
        result = order86_facts(json.loads(path.read_text()))
        self.assertEqual(result["fresh_check_ns"], 176_646_651)
        self.assertEqual(result["outside_fresh_ns"], 5_205_473)
        self.assertEqual(result["settled_to_first_ns"], 200_947_204)
        self.assertFalse(result["second_pass_branches_known"])


if __name__ == "__main__":
    unittest.main()
