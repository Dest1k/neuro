"""CPU-only group close and one-resume checks on the real RequestGate."""

from pathlib import Path
from types import SimpleNamespace
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[2])]
from epoch97 import close_pair
from group_hold import GroupHold
from inference_control import Decision, Policy, RequestGate


def idle_sample():
    return SimpleNamespace(running=0, waiting=0, prefill=False, decoding=False,
                           ttft_ms=None, itl_ms=None, kv_fraction=.3)


class Fixture:
    def __init__(self):
        self.now = 0
        self.actions = []
        self.gate = RequestGate(self.publish, Policy(),
                                clock=lambda: self.now * 1_000_000)
        self.hold = GroupHold(2)

    def publish(self, action, epoch, sample):
        self.actions.append((action, epoch))

    def arrive(self):
        ticket, = self.gate.arrive()
        self.hold.tickets += (ticket,)
        self.hold.remaining -= 1
        return ticket

    def complete_pair(self):
        for _ in range(2):
            ticket = self.arrive()
            self.gate.payload(ticket)
        return self.hold.tickets

    def observe(self, read=idle_sample):
        return self.gate.observe(read, raise_on_error=True, confirmed_idle=True)


class Epoch97Tests(unittest.TestCase):
    def test_two_linked_requests_produce_one_resume(self):
        fixture = Fixture()
        tickets = fixture.complete_pair()
        self.assertEqual([ticket.epoch for ticket in tickets], [1, 2])
        self.assertEqual((fixture.gate._epoch, fixture.gate._revision), (2, 4))
        published = len(fixture.actions)
        self.assertEqual(close_pair(fixture.gate, fixture.hold), (2, 6))
        self.assertEqual(len(fixture.actions), published)
        self.assertFalse(fixture.gate._open or fixture.gate._pending
                         or fixture.gate._uncertain)
        action = fixture.observe()
        self.assertEqual(action, Decision(1000, False, "idle"))
        self.assertEqual(len(fixture.actions), published + 1)
        self.assertEqual(fixture.actions[-1], (action, 2))
        self.assertEqual([a.permille for a, _ in fixture.actions[published:]], [1000])

    def test_new_demand_during_observation_supersedes_resume(self):
        fixture = Fixture()
        fixture.complete_pair()
        close_pair(fixture.gate, fixture.hold)
        published = len(fixture.actions)

        def read():
            fixture.arrive()
            return idle_sample()

        action = fixture.observe(read)
        self.assertEqual(action, Decision(0, False, "superseded"))
        self.assertTrue(fixture.gate._open)
        self.assertEqual([a.permille for a, _ in fixture.actions[published:]], [0])

    def test_new_demand_after_close_cannot_pass_saved_epoch_or_revision(self):
        fixture = Fixture()
        fixture.complete_pair()
        expected = close_pair(fixture.gate, fixture.hold)
        ticket = fixture.arrive()
        self.assertNotEqual((fixture.gate._epoch, fixture.gate._revision), expected)
        self.assertEqual(ticket.epoch, expected[0] + 1)
        self.assertEqual(fixture.observe(), Decision(0, False, "arrival"))
        self.assertTrue(all(action.permille == 0 for action, _ in fixture.actions))

    def test_new_demand_between_close_and_validation_is_rejected(self):
        fixture = Fixture()
        fixture.complete_pair()
        end_group = fixture.gate.end_group

        def close_then_arrive(tickets):
            end_group(tickets)
            fixture.arrive()

        fixture.gate.end_group = close_then_arrive
        with self.assertRaisesRegex(ValueError, "changed request group"):
            close_pair(fixture.gate, fixture.hold)
        self.assertEqual(fixture.observe(), Decision(0, False, "arrival"))
        self.assertTrue(all(action.permille == 0 for action, _ in fixture.actions))

    def test_incomplete_group_cannot_close_or_resume(self):
        fixture = Fixture()
        fixture.arrive()
        with self.assertRaisesRegex(ValueError, "complete pair"):
            close_pair(fixture.gate, fixture.hold)
        self.assertTrue(fixture.gate._open)
        self.assertEqual(fixture.observe().permille, 0)
        self.assertTrue(all(action.permille == 0 for action, _ in fixture.actions))

    def test_changed_foreign_or_extra_group_cannot_close_or_resume(self):
        for mode in ("foreign", "extra", "completed-extra", "failed"):
            with self.subTest(mode=mode):
                fixture = Fixture()
                tickets = fixture.complete_pair()
                if mode == "foreign":
                    other = RequestGate(lambda *args: None, Policy())
                    fixture.hold.tickets = tickets[0], other.arrive()[0]
                elif mode == "extra":
                    fixture.gate.arrive()
                elif mode == "completed-extra":
                    extra, = fixture.gate.arrive()
                    fixture.gate.payload(extra)
                    fixture.gate.end(extra)
                else:
                    fixture.hold.failed = True
                before = fixture.gate._revision, fixture.gate._open.copy()
                with self.assertRaises(ValueError):
                    close_pair(fixture.gate, fixture.hold)
                self.assertEqual((fixture.gate._revision, fixture.gate._open), before)
                self.assertEqual(fixture.observe().permille, 0)
                self.assertTrue(all(action.permille == 0 for action, _ in fixture.actions))

    def test_uncertain_or_positively_running_group_stays_held(self):
        for mode in ("uncertain", "positive"):
            with self.subTest(mode=mode):
                fixture = Fixture()
                tickets = fixture.complete_pair()
                if mode == "uncertain":
                    fixture.gate.disconnected(tickets[0])
                else:
                    fixture.gate._policy.duty = 1000
                with self.assertRaises(ValueError):
                    close_pair(fixture.gate, fixture.hold)
                self.assertEqual(fixture.observe().permille, 0)
                self.assertTrue(all(action.permille == 0 for action, _ in fixture.actions))


if __name__ == "__main__":
    unittest.main()
