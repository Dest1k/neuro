"""Synthetic observation integrity tests without device access or dispatch."""
import copy
import hashlib
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from retained_observation import verify_retained


def digest(item, sort=False):
    return hashlib.sha256(json.dumps(item, sort_keys=sort).encode()).hexdigest()


class Evidence(unittest.TestCase):
    def setUp(self):
        self.origin = {"event": "offline", "spec": {"example.py": "f"*64}}
        pin = digest(self.origin, True)
        self.rows = {k: {"origin": pin, "t": [1, t]} for t, k in
                     enumerate(("start", "hold", "held", "spent", "unhold", "restored"), 1)}
        self.rows["origin"] = self.origin
        self.hw = dict(prehold_ns=100, held_ns=200, split_ns=90, max_gap_ns=250_000_000,
                       intervals=[150] + [[2*i, 2*i+1] for i in range(25)])
        self.rows["success"] = {"hardware": self.hw}
        self.audit = self.inventory()

    def inventory(self):
        rows = {k+".json": digest(v, k=="origin") for k,v in self.rows.items()}
        return dict(self.origin["spec"], mutex=hashlib.sha256(b"").hexdigest(), **rows)

    def test_inventory(self):
        proof = verify_retained(self.rows, self.audit, self.origin)
        self.assertEqual(proof, self.audit)
        self.audit.clear()
        self.assertEqual(proof, self.inventory())

    def test_sorted_local_copy_cannot_replace_observed_bytes(self):
        observed = json.loads(json.dumps(self.rows))
        proof = verify_retained(observed, self.audit, self.origin)
        local = json.loads(json.dumps(observed, sort_keys=True))
        self.assertEqual(observed, local)
        self.assertNotEqual(proof["success.json"], digest(local["success"]))
        with self.assertRaises(AssertionError):
            verify_retained(local, proof, self.origin)

    def test_incomplete_or_conflicting(self):
        for key in ("held", "unhold", "restored", "spent", "success"):
            record = self.rows.pop(key)
            with self.assertRaises(AssertionError):
                verify_retained(self.rows, self.inventory(), self.origin)
            self.rows[key] = record
        for key in ("aborted", "verify-failed", "observation-error", "client-fault"):
            self.rows[key] = {}
            with self.assertRaises(AssertionError):
                verify_retained(self.rows, self.inventory(), self.origin)
            del self.rows[key]

    def test_origin_and_file_set(self):
        for key in self.audit:
            altered = self.audit.copy()
            altered[key] = "0"*64
            with self.assertRaises(AssertionError):
                verify_retained(self.rows, altered, self.origin)
        with self.assertRaises(AssertionError):
            verify_retained(self.rows, dict(self.audit, extra="a"*64), self.origin)
        self.rows["hold"]["origin"] = "0"*64
        with self.assertRaises(AssertionError):
            verify_retained(self.rows, self.inventory(), self.origin)

    def test_all_calls_must_be_complete(self):
        saved = copy.deepcopy(self.hw["intervals"])
        for bad in ([-1,-1], [1,-1], [2,1], [True,2], [1,91]):
            for slot in range(1,26):
                self.hw["intervals"][slot] = bad
                with self.assertRaises(AssertionError):
                    verify_retained(self.rows, self.inventory(), self.origin)
                self.hw["intervals"][slot] = saved[slot]
        self.hw["intervals"].pop()
        with self.assertRaises(AssertionError):
            verify_retained(self.rows, self.inventory(), self.origin)

    def test_limits_and_order(self):
        for key in ("split_ns", "max_gap_ns"):
            old = self.hw[key]
            self.hw[key] = 250_000_001
            with self.assertRaises(AssertionError):
                verify_retained(self.rows, self.inventory(), self.origin)
            self.hw[key] = old
        self.rows["held"]["t"] = self.rows["hold"]["t"]
        with self.assertRaises(AssertionError):
            verify_retained(self.rows, self.inventory(), self.origin)


if __name__ == "__main__":
    unittest.main()
