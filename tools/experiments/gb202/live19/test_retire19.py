"""Synthetic socket tables. No connections or device access."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from direct_series import direct_idle, owners_verified, paired_window48, rejected_pairs48


def endpoint(label):
    return {"front": ("front", 30000), "engine": ("engine", 30000),
            "zero": ("0.0.0.0", 0), "a": ("client", 10), "b": ("client", 11)}[label]


class FullSeries(unittest.TestCase):
    def test_queue_is_not_an_idle_witness(self):
        for transient in ("receive-queue", "send-queue"):
            self.assertIs(direct_idle(transient), False)
        self.assertIs(direct_idle("paired"), True)
        for status in ("sender", "listeners", "unmatched", "transition", "unowned", "duplicate", None):
            with self.assertRaises(AssertionError) as fault:
                direct_idle(status)
            self.assertEqual(fault.exception.mismatch, dict(field="direct48", reason=status))

    def owners(self, rows, readers, proxies):
        head = "sl local_address rem_address st\n"
        row = "1: {} {} {} 00000000:00000000 0 0 0 0 {}\n"
        host = head + row.format("front", "zero", "0A", 9)
        engine = head + row.format("engine", "zero", "0A", 10)
        host += "".join(row.format(*x) for x in rows)
        return owners_verified(host, engine, "front", "engine", readers, proxies, endpoint)

    def test_bad_owner_after_transition(self):
        rows = [("a", "front", "02", 7), ("b", "front", "01", 8)]
        self.assertTrue(self.owners(rows, {7, 8}, {9}))
        for before in ({7, 8}, {7}):
            for after in ({7, 8}, {7}):
                self.assertEqual(self.owners(rows, before & after, {9}), 8 in before & after)

    def test_missing_peer_listener_and_ambiguous_role(self):
        self.assertFalse(self.owners([("front", "a", "01", 3)], {7}, {9}))
        self.assertFalse(self.owners([], {7}, set()))
        self.assertFalse(self.owners([], {9}, {9}))
        self.assertFalse(self.owners([("a", "engine", "01", 7)], {7}, {9}))

    def test_failed_prefix_cannot_be_erased(self):
        for bad in ("sender", "unowned", "duplicate", "listeners", "error", "send-queue"):
            sequence = iter(["paired", bad, "paired", "paired"])
            ok, reads = paired_window48(sequence.__next__, lambda: 10)
            self.assertFalse(ok)
            self.assertEqual([status for status, _ in reads], ["paired", bad])

    def test_short_connection_and_fresh_isolated_series(self):
        # The client's descriptor may go away between the two owner reads.
        # Keep both ends of a matched connection in the table snapshot.
        rows = [("a", "front", "01", 7), ("front", "a", "01", 8)]
        for before in ({7}, set()):
            for after in ({7}, set()):
                with self.subTest(before=before, after=after):
                    known = self.owners(rows, before & after, {9})
                    initial = "paired" if known else "sender"
                    samples = iter((initial, "paired", "paired"))
                    ok, trace = paired_window48(samples.__next__, lambda: 10)
                    self.assertEqual(ok, bool(before and after))
                    if not ok:
                        self.assertEqual(trace, [("sender", 0)])
                        self.assertEqual(list(samples), ["paired", "paired"])

        # A new observation after drain can establish current readiness only.
        self.assertTrue(self.owners([], set(), {9}))
        self.assertTrue(paired_window48(lambda: "paired", lambda: 10)[0])

    def test_failed_body_check_uses_only_completed_reads(self):
        for stamps, states, cause in (
            ([0, 250_000_000], [], "before-sample"),
            ([0, 1, 2, 250_000_000], ["paired"], "before-sample"),
            ([0, 1, 250_000_000], ["sender"], "sample-time"),
            ([1, 2, 0], ["paired"], "sample-time"),
            ([0, 1, 2, 3, 4], ["paired", "sender"], "status"),
            (range(17), ["transition"] * 7 + ["sender"], "status"),
            (range(17), ["transition", "paired"] * 4, "exhausted"),
        ):
            with self.subTest(cause=cause, states=states):
                times, samples = iter(stamps), iter(states)
                ok, reads = paired_window48(samples.__next__, times.__next__)
                self.assertFalse(ok)
                self.assertEqual(list(samples), [])
                self.assertEqual(list(times), [])
                fault = rejected_pairs48(reads, 30, 50, 53)
                self.assertIsInstance(fault, AssertionError)
                self.assertEqual(fault.mismatch, dict(
                    field="direct", cause=cause, monotonic_ns=tuple(reads),
                    interim_ns=30, until_ns=50, decision_ns=53,
                    owner_unverified=bool(states and states[-1] == "sender")))
                reads.clear()
                self.assertEqual([s for s, _ in fault.mismatch["monotonic_ns"]], states)

    def test_verified_transition_and_limits(self):
        sequence = iter(["transition", "paired", "paired"])
        self.assertTrue(paired_window48(sequence.__next__, lambda: 0)[0])
        ok, reads = paired_window48(lambda: "transition", lambda: 0)
        self.assertFalse(ok)
        self.assertEqual(len(reads), 8)
        clock = iter([0, 0, 1, 2, 250_000_000])
        self.assertFalse(paired_window48(lambda: "paired", clock.__next__)[0])


if __name__ == "__main__":
    unittest.main()
