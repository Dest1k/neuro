"""Pure conditional-return review. Nothing controls a device or a service."""

import sys
import unittest
from dataclasses import replace
from itertools import product
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from experiments.gb202.return_boundary import (
    Receipt,
    Scope,
    Snapshot,
    conditional_release,
    idle_check,
    recorded_decision,
    resume_observation,
)

OWNER = Scope(boot=1, activation=2, runtime=3, generation=4, hold_id=5)
HELD = Snapshot(
    OWNER,
    held=True,
    stopped=True,
    permitted=True,
    demand=False,
    requests_known=True,
    gpu_known=True,
)
OTHER = replace(OWNER, hold_id=6)


class ReturnBoundaryTests(unittest.TestCase):
    def test_owner_fields_are_independent(self):
        for field in ("boot", "activation", "runtime", "generation", "hold_id"):
            for value in (88, True, -1, None):
                with self.subTest(field=field, value=value):
                    other = replace(OWNER, **{field: value})
                    changed = replace(HELD, scope=other)
                    self.assertIs(conditional_release(changed, OWNER), changed)
                    self.assertIs(conditional_release(HELD, other), HELD)

    def test_unchanged_generations_cannot_identify_a_new_hold(self):
        new = replace(HELD, scope=OTHER)
        self.assertEqual(
            (OWNER.runtime, OWNER.generation), (OTHER.runtime, OTHER.generation)
        )
        self.assertIs(conditional_release(new, OWNER), new)
        self.assertFalse(conditional_release(new, OTHER).held)

    def test_interleavings_do_not_use_the_last_client_read(self):
        # Four observable changes, an indistinguishable new hold, and known demand.
        changes = {
            "generation": replace(HELD, scope=replace(OWNER, generation=6)),
            "unknown": replace(HELD, requests_known=False),
            "gpu": replace(HELD, gpu_known=False),
            "power": replace(HELD, permitted=False),
            "new_hold": replace(HELD, scope=OTHER),
            "request": replace(HELD, demand=True),
        }

        def visible(snapshot):
            return (
                replace(snapshot.scope, hold_id=OWNER.hold_id) == OWNER
                and snapshot.eligible()
                and snapshot.held
            )

        for when, (kind, actual) in product(
            ("while_saving", "after_read"), changes.items()
        ):
            with self.subTest(when=when, kind=kind):
                client_read = actual if when == "while_saving" else HELD
                self.assertEqual(
                    visible(client_read),
                    when == "after_read" or kind in ("request", "new_hold"),
                )
                result = conditional_release(actual, OWNER)
                if kind == "request":
                    self.assertFalse(result.held)
                    self.assertTrue(result.stopped and result.demand)
                    self.assertEqual(recorded_decision(result, OWNER), "defer")
                    self.assertFalse(idle_check(result, OWNER, True))
                else:
                    self.assertIs(result, actual)
                    self.assertEqual(recorded_decision(result, OWNER), "unknown")

    def test_no_inference_from_partial_or_untyped_evidence(self):
        for field in ("held", "stopped", "permitted", "requests_known", "gpu_known"):
            for value in (False, None, 1):
                change = replace(HELD, **{field: value})
                with self.subTest(field=field, value=value):
                    self.assertIs(conditional_release(change, OWNER), change)
        for value in (None, 0, 1):
            change = replace(HELD, demand=value)
            self.assertIs(conditional_release(change, OWNER), change)

    def test_read_only_after_lost_reply_for_both_results(self):
        for demand, decision in [(False, "idle_check"), (True, "defer")]:
            with self.subTest(demand=demand):
                before = replace(HELD, demand=demand)
                after = conditional_release(before, OWNER)
                self.assertEqual(recorded_decision(before, OWNER), "unknown")
                self.assertEqual(
                    after, replace(before, held=False, receipt=Receipt(OWNER, decision))
                )
                self.assertEqual(recorded_decision(after, OWNER), decision)
                # Subsequent input is not the reason for the earlier decision.
                self.assertEqual(
                    recorded_decision(replace(after, demand=not demand), OWNER),
                    decision,
                )
                new = replace(after, scope=OTHER, held=True)
                self.assertEqual(recorded_decision(new, OWNER), decision)
                self.assertFalse(idle_check(new, OWNER, True))
                self.assertEqual(recorded_decision(new, OTHER), "unknown")
                later = conditional_release(new, OTHER)
                self.assertEqual(recorded_decision(later, OWNER), "unknown")
                self.assertEqual(recorded_decision(later, OTHER), decision)

    def test_absent_or_inconsistent_receipt_is_not_success(self):
        state = conditional_release(HELD, OWNER)
        for damaged in (
            replace(state, held=True),
            replace(state, receipt=None),
            replace(state, receipt=Receipt(OWNER, "bad")),
            replace(state, receipt=Receipt(OTHER, "idle_check")),
            replace(state, receipt=Receipt(replace(OWNER, boot=True), "idle_check")),
        ):
            with self.subTest(snapshot=damaged):
                self.assertEqual(recorded_decision(damaged, OWNER), "unknown")
                self.assertFalse(idle_check(damaged, OWNER, True))
                self.assertIs(conditional_release(damaged, OWNER), damaged)

    def test_duplicate_delivery_cannot_change_a_later_hold(self):
        state = conditional_release(HELD, OWNER)
        self.assertIs(conditional_release(state, OWNER), state)
        for receipt in (None, state.receipt):
            new = replace(state, held=True, scope=OTHER, receipt=receipt)
            self.assertIs(conditional_release(new, OWNER), new)
            self.assertTrue(new.held)

    def test_request_or_hold_before_and_during_resume(self):
        idle = conditional_release(HELD, OWNER)

        def classify(*frames, confirmed=True, completed=True):
            return resume_observation(
                frames, OWNER, idle_confirmed=confirmed, completed=completed
            )

        self.assertEqual(classify(idle), "consistent")
        self.assertEqual(classify(idle, confirmed=False), "deferred")
        self.assertEqual(classify(idle, completed=False), "unconfirmed")
        for change in (
            replace(idle, demand=True),
            replace(idle, scope=OTHER, held=True),
            replace(idle, requests_known=False),
            replace(idle, permitted=False),
            replace(idle, gpu_known=False),
            replace(idle, scope=replace(OWNER, boot=9)),
        ):
            with self.subTest(change=change):
                self.assertEqual(classify(change), "deferred")
                self.assertEqual(classify(idle, change), "cancelled")
                self.assertEqual(classify(idle, change, idle), "cancelled")

    def test_deferred_decision_needs_a_fresh_idle_check(self):
        delayed = conditional_release(replace(HELD, demand=True), OWNER)
        drained = replace(delayed, demand=False)
        self.assertEqual(recorded_decision(drained, OWNER), "defer")
        self.assertFalse(idle_check(drained, OWNER, False))
        self.assertTrue(idle_check(drained, OWNER, True))


if __name__ == "__main__":
    unittest.main()
