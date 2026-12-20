import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from read_host import SERIES, WARMUP, timings

MARKER = b"NHOSTMARKS47 1\n"


def counts(attempts):
    rollover = (attempts + SERIES - 1) // SERIES
    return {0: attempts - rollover, 1: rollover}


def record(key, count, gaps=0, gap=None, host=None, gpu=None, read=500, issue=None):
    host = [1000, 2000, 3000, 4000, 20000, 1000, 1000] if host is None else host
    gpu = [0, 0, 0, 0, 0] if gpu is None else gpu
    issue = [1000, 2000, 3000, 4000] if issue is None else issue
    gap = gaps * 12000 if gap is None else gap
    fields = [key, count, *host, gaps, gap, *gpu, read, *issue]
    return ("NSTEP2 " + " ".join(str(value) for value in fields) + "\n").encode()


def records(attempts):
    group_counts = counts(attempts)
    gap_counts = counts(attempts - 1)
    return [record(key, count, gap_counts[key]) for key, count in group_counts.items() if count]


def evidence(attempts):
    return MARKER + b"".join(records(attempts))


class HostReadTests(unittest.TestCase):
    def reject(self, data, attempts):
        with self.assertRaises(ValueError):
            timings(data, attempts)

    def test_minimum_one_attempt_and_no_stream(self):
        result = timings(evidence(1), WARMUP + 1)
        self.assertEqual(result["profile"], "HOSTMARKS47")
        self.assertEqual(result["measured"], 1)
        self.assertEqual(result["event_samples"], 0)
        self.assertEqual(len(result["groups"]), 1)
        group = result["groups"][0]
        self.assertTrue(group["rollover"])
        self.assertFalse(group["events"])
        self.assertFalse(group["hit"])
        self.assertEqual(group["count"], 1)
        self.assertEqual(group["gap_count"], 0)
        self.assertIsNone(group["mean_gap_us"])
        self.assertIsNone(group["mean_stream_us"])
        self.assertEqual(group["mean_host_us"]["wait"], 1.0)
        self.assertEqual(group["mean_issue_us"]["read_frame"], 0.5)

    def test_series_boundaries_and_exact_gaps(self):
        for accounted in (1, 2, 63, 64, 65, 127, 128, 129, 384):
            with self.subTest(accounted=accounted):
                result = timings(evidence(accounted), WARMUP + accounted)
                self.assertEqual(result["measured"], accounted)
                expected = counts(accounted)
                expected_gaps = counts(accounted - 1)
                self.assertEqual(sum(group["count"] for group in result["groups"]), accounted)
                self.assertEqual(sum(group["gap_count"] for group in result["groups"]), accounted - 1)
                for group in result["groups"]:
                    key = 1 if group["rollover"] else 0
                    self.assertEqual(group["count"], expected[key])
                    self.assertEqual(group["gap_count"], expected_gaps[key])
                    self.assertIsNone(group["mean_stream_us"])

    def test_hostmarks47_group_shape(self):
        result = timings(evidence(128), WARMUP + 128)
        self.assertEqual([group["count"] for group in result["groups"]], [126, 2])
        self.assertEqual([group["gap_count"] for group in result["groups"]], [125, 2])

    def test_plain_t_and_mixed_profiles_rejected(self):
        self.reject(evidence(1).split(b"\n", 1)[1], WARMUP + 1)
        for key in (2, 3, 4, 5, 6, 7):
            with self.subTest(key=key):
                self.reject(MARKER + record(key, 1), WARMUP + 1)
        self.reject(MARKER + evidence(1), WARMUP + 1)
        self.reject(evidence(1).replace(b"NSTEP2", b"NSTEP1"), WARMUP + 1)
        self.reject(evidence(1) + b"NHIT1 0 0 0\n", WARMUP + 1)

    def test_markers_and_framing_rejected(self):
        self.reject(evidence(1).replace(MARKER, b"NHOSTMARKS47 0\n"), WARMUP + 1)
        self.reject(record(1, 1) + MARKER + record(1, 1), WARMUP + 2)
        self.reject(MARKER, WARMUP + 1)
        self.reject(evidence(1) + b"garbage\n", WARMUP + 1)
        self.reject(evidence(1) + b"\n", WARMUP + 1)
        self.reject(evidence(1).decode(), WARMUP + 1)

    def test_truncated_last_duration(self):
        for size in (1, 2):
            self.reject(evidence(1)[:-size], WARMUP + 1)

    def test_gap_covers_tail_and_next_lead(self):
        # The second attempt starts after the first postcheck and finish.
        def pair(ns):
            return MARKER + record(0, 1) + record(1, 1, 1, gap=ns)
        timings(pair(12000), WARMUP + 2)
        self.reject(pair(11999), WARMUP + 2)
        self.reject(MARKER + record(0, 2, 1, gap=30000)
                    + record(1, 1, 1, gap=1999), WARMUP + 3)

    def test_missing_attempts_and_groups_rejected(self):
        self.reject(evidence(65), WARMUP + 64)
        self.reject(evidence(65), WARMUP + 66)
        self.reject(MARKER + record(0, 63, 63), WARMUP + 65)
        for attempts in (True, False, WARMUP, WARMUP - 1, 257.0):
            with self.subTest(attempts=attempts):
                self.reject(evidence(1), attempts)

    def test_wrong_group_weights_rejected(self):
        data = MARKER + record(0, 64, 63) + record(1, 1, 1)
        self.reject(data, WARMUP + 65)
        self.reject(MARKER + record(0, 1) + record(0, 1), WARMUP + 2)

    def test_gap_totals_and_group_assignment_rejected(self):
        self.reject(MARKER + record(0, 63, 61) + record(1, 1, 1), WARMUP + 64)
        self.reject(MARKER + record(0, 126, 2) + record(1, 2, 125), WARMUP + 128)
        self.reject(MARKER + record(1, 1, 0, gap=1), WARMUP + 1)
        self.reject(MARKER + record(1, 1, 2), WARMUP + 1)

    def test_nested_intervals_rejected(self):
        self.reject(MARKER + record(1, 1, read=4001), WARMUP + 1)
        self.reject(MARKER + record(1, 1, issue=[10000, 10000, 10000, 10000]), WARMUP + 1)
        self.reject(MARKER + record(1, 1, issue=[0, 0, 0, 0]), WARMUP + 1)
        host = [1000, 2000, 3000, 4000, 0, 1000, 1000]
        self.reject(MARKER + record(1, 1, host=host), WARMUP + 1)

    def test_any_nonzero_gpu_field_rejected(self):
        for index in range(5):
            with self.subTest(index=index):
                gpu = [0, 0, 0, 0, 0]
                gpu[index] = 1
                self.reject(MARKER + record(1, 1, gpu=gpu), WARMUP + 1)

    def test_malformed_numbers_rejected(self):
        self.reject(evidence(1).replace("1000".encode(), b"-1000", 1), WARMUP + 1)
        self.reject(evidence(1).replace("1000".encode(), str(1 << 63).encode(), 1), WARMUP + 1)
        self.reject(evidence(1).replace(b"4000\n", b"4000 0\n", 1), WARMUP + 1)


if __name__ == "__main__":
    unittest.main()
