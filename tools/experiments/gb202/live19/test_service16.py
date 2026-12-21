"""Synthetic service records and anonymous observations. No host access."""
from hashlib import sha256
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from service_history import review_history
from verify_service import sender_flags


def encode(data):
    raw = json.dumps({"data": data}, sort_keys=True).encode()
    return raw, sha256(raw).hexdigest()


def record():
    def edge(t):
        return dict(open=True, at=t, active=3, pending=0)
    def observation(t):
        c = dict(ready=True, no_hold=True, gpu_known=True, generation=1, unknown=0)
        return dict(left=edge(t), right=edge(t + 1), coord=c, coord_end=c.copy(),
                    paired=True, front=False, engine=dict(complete=True, busy=True,
                                                         active=3, unknown=0))
    zero = dict(holders=0, maps=0, runners=0)
    return dict(begin=1, end=7, locked=True, services=True, independent=True,
                missing=True, missing_end=True, stable=True, released=True,
                holders=zero, end_holders=zero.copy(), final=edge(6),
                first=observation(2), second=observation(4),
                first_direct="paired", second_direct="paired",
                direct_history=[[["paired", 10], ["paired", 20]] for _ in range(2)],
                direct_owners=[[True, True], [True, True]],
                direct_flags=[[[[True, True]], []] for _ in range(2)])


class ServiceHistory(unittest.TestCase):
    def reject(self, data):
        with self.assertRaises(ValueError):
            review_history(*encode(data), runtime=1)

    def test_complete_busy_service(self):
        self.assertEqual(review_history(*encode(record()), runtime=1), (2, 2))

    def test_missing_final_checks_and_stale_boundaries(self):
        for key in ("final", "end_holders", "missing_end", "end", "stable",
                    "released", "second", "second_direct", "direct_flags"):
            data = record()
            del data[key]
            self.reject(data)
        for key, value in (("fault", None), ("independent", False), ("services", 1),
                           ("final", dict(open=True, at=5)), ("end", 5),
                           ("end_holders", dict(holders=0, maps=0, runners=1))):
            self.reject(dict(record(), **{key: value}))

    def test_residue14_and_verify15_reject_even_with_completed_suffix(self):
        for index, times, misses in (
            (0, [38224788, 83767684, 129202240], None),
            (1, [49336751, 87983336, 135790988, 181725293], [[True, False], [False, False]]),
        ):
            data = record()
            states = ["paired"] * len(times)
            states[-3] = "sender"
            data["direct_history"][index] = list(zip(states, times))
            data["direct_owners"][index] = [s != "sender" for s in states]
            if misses is None:
                del data["direct_flags"]
            else:
                data["direct_flags"][index] = [[], misses, [], []]
            self.reject(data)
            _, pin = encode(data)
            # Even a complete-looking replacement cannot verify against the old pin.
            with self.assertRaisesRegex(ValueError, "different observation"):
                review_history(encode(record())[0], pin, runtime=1)

    def test_known_foreign_sender_and_transient_are_indistinguishable(self):
        # The ground truth at table time is available only in the fixture.
        table = "sl local_address rem_address st\n1: src dst 01 0 0 0 0 0 7"
        observed = []
        for at_read in ({7}, set()):
            before, after = {4}, {4}
            bits = sender_flags(table, "reader", "proxy", (before, after), (set(), set()),
                                lambda _: ("reader", 30000))
            observed.append((7 in at_read, bits))
            data = record()
            data["direct_flags"][1][0] = bits
            self.reject(data)
        self.assertEqual(observed, [(True, [[False, False]]), (False, [[False, False]])])

    def test_incomplete_and_hidden_failure(self):
        for key in ("direct_history", "direct_owners", "direct_flags"):
            data = record()
            data[key].pop()
            self.reject(data)
        data = record()
        data["second_direct"] = "incomplete"
        self.reject(data)
        data = record()
        data["direct_owners"][1][0] = False
        self.reject(data)
        data = record()
        data["first"]["coord_end"]["no_hold"] = False
        self.reject(data)
        data = record()
        data["second"]["engine"]["complete"] = False
        self.reject(data)

    def test_duplicate_fields_and_malformed_input(self):
        for raw in (b'{"data": {}, "data": {}}', b'{"data": null}', b'{}'):
            with self.assertRaises(ValueError):
                review_history(raw, sha256(raw).hexdigest(), runtime=1)


if __name__ == "__main__":
    unittest.main()
