# SPDX-License-Identifier: MIT
"""B50-shaped synthetic isolation checks without system or network access."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from resume_model import MS, Snapshot, resume_ready


def checks(**changes):
    result = {name: True for name in
              ("rules", "authorization", "gateway", "recovery", "contexts", "delivery")}
    result.update(changes)
    return result


class ResumeModelTests(unittest.TestCase):
    def snapshot(self, **changes):
        values = dict(generation=7, started_ns=0, completed_ns=173 * MS,
                      fingerprint="full-state-A")
        values.update(changes)
        return Snapshot(**values)

    def test_b50_margin_is_not_a_state_change_proof(self):
        snapshot = self.snapshot()
        self.assertTrue(resume_ready(snapshot, now_ns=179 * MS, ready_ns=174 * MS,
            generation=7, current_fingerprint="full-state-A", checks=checks()))
        self.assertFalse(resume_ready(snapshot, now_ns=179 * MS, ready_ns=174 * MS,
            generation=7, current_fingerprint="full-state-B", checks=checks()))

    def test_internal_and_publication_deadlines(self):
        snapshot = self.snapshot()
        self.assertFalse(resume_ready(snapshot, now_ns=181 * MS, ready_ns=174 * MS,
            generation=7, current_fingerprint="full-state-A", checks=checks()))
        late = Snapshot(generation=7, started_ns=30 * MS, completed_ns=173 * MS,
                        fingerprint="full-state-A")
        self.assertFalse(resume_ready(late, now_ns=401 * MS, ready_ns=174 * MS,
            generation=7, current_fingerprint="full-state-A", checks=checks(),
            fresh_limit_ns=500 * MS))

    def test_ttl_and_all_required_checks(self):
        snapshot = Snapshot(generation=7, started_ns=200 * MS,
                            completed_ns=300 * MS, fingerprint="full-state-A")
        self.assertFalse(resume_ready(snapshot, now_ns=651 * MS, ready_ns=500 * MS,
            generation=7, current_fingerprint="full-state-A", checks=checks(),
            fresh_limit_ns=500 * MS, publish_limit_ns=200 * MS))
        self.assertFalse(resume_ready(self.snapshot(), now_ns=179 * MS, ready_ns=174 * MS,
            generation=7, current_fingerprint="full-state-A", checks=checks(recovery=False)))
        self.assertFalse(resume_ready(self.snapshot(full=False), now_ns=179 * MS,
            ready_ns=174 * MS, generation=7,
            current_fingerprint="full-state-A", checks=checks()))

    def test_ready_before_full_read_is_rejected(self):
        with self.assertRaises(ValueError):
            resume_ready(self.snapshot(), now_ns=179 * MS, ready_ns=0,
                generation=7, current_fingerprint="full-state-A", checks=checks())

    def test_empty_fingerprints_are_rejected(self):
        for empty in ("", " ", None):
            with self.subTest(empty=empty):
                self.assertFalse(resume_ready(self.snapshot(fingerprint=empty),
                    now_ns=179 * MS, ready_ns=174 * MS, generation=7,
                    current_fingerprint=empty, checks=checks()))
                self.assertFalse(resume_ready(self.snapshot(), now_ns=179 * MS,
                    ready_ns=174 * MS, generation=7,
                    current_fingerprint=empty, checks=checks()))

    def test_future_recovery_is_rejected(self):
        with self.assertRaises(ValueError):
            resume_ready(self.snapshot(), now_ns=179 * MS, ready_ns=200 * MS,
                generation=7, current_fingerprint="full-state-A", checks=checks())

    def test_future_snapshot_and_wrong_generation_are_rejected(self):
        snapshot = self.snapshot()
        with self.assertRaises(ValueError):
            resume_ready(snapshot, now_ns=100 * MS, ready_ns=50 * MS,
                generation=7, current_fingerprint="full-state-A", checks=checks())
        with self.assertRaises(ValueError):
            resume_ready(snapshot, now_ns=179 * MS, ready_ns=174 * MS,
                generation=8, current_fingerprint="full-state-A", checks=checks())


if __name__ == "__main__":
    unittest.main()
