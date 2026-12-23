"""Offline tests only: no hardware, model, network or operator files."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from duration_model import (
    CONTINUOUS_SECONDS,
    CURRENT_LIMITS,
    MAX_RECEIPTS_PER_RANK,
    NATIVE_MAX_SECONDS,
    OUTPUT_LIMIT_BYTES,
    PARENT_PACKET_BYTES,
    PARENT_STATUS_LIMIT_BYTES,
    PROPOSED_LIMITS,
    RANKS,
    RECEIPT_LIMIT_BYTES,
    REPLAY_SECONDS_PER_RANK,
    STEADY_SECONDS,
    WARMUP_SECONDS,
    WINDOW_SECONDS,
    Limits,
    NS,
    parent_status_size,
    progress_byte_bound,
    progress_line_limit,
    progress_row_bound,
    proof_timeout_sum,
    steady_progress,
    validate_steady_markers,
)


class DurationModel(unittest.TestCase):
    def test_minimum_extension_preserves_existing_margins(self):
        self.assertEqual((WARMUP_SECONDS, STEADY_SECONDS, CONTINUOUS_SECONDS), (10, 60, 70))
        self.assertEqual(CURRENT_LIMITS, Limits(36, 40, 46))
        self.assertEqual(PROPOSED_LIMITS, Limits(106, 110, 116))
        self.assertEqual(PROPOSED_LIMITS.binary - PROPOSED_LIMITS.worker,
                         CURRENT_LIMITS.binary - CURRENT_LIMITS.worker)
        self.assertEqual(PROPOSED_LIMITS.parent - PROPOSED_LIMITS.binary,
                         CURRENT_LIMITS.parent - CURRENT_LIMITS.binary)
        self.assertLessEqual(PROPOSED_LIMITS.binary, NATIVE_MAX_SECONDS)
        self.assertEqual(WINDOW_SECONDS - PROPOSED_LIMITS.worker, 194)

    def test_invalid_limits_are_rejected(self):
        with self.assertRaises(ValueError):
            Limits(120, 121, 122)
        with self.assertRaises(ValueError):
            Limits(110, 110, 116)
        with self.assertRaises(ValueError):
            CURRENT_LIMITS.extend(-1)
        with self.assertRaises(ValueError):
            CURRENT_LIMITS.extend(True)

    def test_progress_rows_fit_output_cap_with_wide_margin(self):
        self.assertEqual(progress_row_bound(70), 1401)
        self.assertEqual(progress_row_bound(PROPOSED_LIMITS.worker), 2121)
        self.assertEqual(progress_line_limit(), 52)
        self.assertEqual(progress_byte_bound(PROPOSED_LIMITS.worker), 110_292)
        self.assertLess(progress_byte_bound(PROPOSED_LIMITS.worker), OUTPUT_LIMIT_BYTES)

    def test_parent_packet_carries_references_not_proof_bodies(self):
        size = parent_status_size()
        self.assertLess(size, PARENT_STATUS_LIMIT_BYTES)
        self.assertLessEqual(size + 1, PARENT_PACKET_BYTES)
        self.assertEqual(parent_status_size(0), 63)
        with self.assertRaises(ValueError):
            parent_status_size(MAX_RECEIPTS_PER_RANK + 1)

    def test_replay_limit_is_not_a_completion_guarantee(self):
        self.assertGreater(proof_timeout_sum(), REPLAY_SECONDS_PER_RANK)
        self.assertEqual(RANKS * MAX_RECEIPTS_PER_RANK * RECEIPT_LIMIT_BYTES, 8 * 1024**3)

    def test_steady_markers_precede_control(self):
        begin = 20 * NS
        self.assertTrue(validate_steady_markers(begin - 10 * NS, begin, begin + 60 * NS,
                                                begin + 60 * NS))
        with self.assertRaises(ValueError):
            validate_steady_markers(begin - 9 * NS, begin, begin + 60 * NS, begin + 60 * NS)
        with self.assertRaises(ValueError):
            validate_steady_markers(begin - 10 * NS, begin, begin + 59 * NS, begin + 60 * NS)
        with self.assertRaises(ValueError):
            validate_steady_markers(begin - 10 * NS, begin, begin + 61 * NS, begin + 60 * NS)

    def test_steady_window_rejects_growth_only_before_marker(self):
        begin = 20 * NS
        end = begin + 60 * NS
        stamps = [begin + i * 100_000_000 for i in range(601)]
        growing = [(stamp, i // 300, 1000) for i, stamp in enumerate(stamps)]
        self.assertTrue(steady_progress(growing, begin, end))
        flat = [(begin - 100_000_000, 0, 1000), (begin - 50_000_000, 7, 1000)]
        flat.extend((stamp, 7, 1000) for stamp in stamps)
        self.assertFalse(steady_progress(flat, begin, end))
        revoked = growing.copy()
        revoked[300] = (stamps[300], 1, 0)
        self.assertFalse(steady_progress(revoked, begin, end))
        del growing[300:302]
        self.assertFalse(steady_progress(growing, begin, end))


if __name__ == "__main__":
    unittest.main()
