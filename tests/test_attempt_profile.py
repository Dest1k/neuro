"""NSTEP parser tests using synthetic aggregate records."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from attempt_profile import timings


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.plain = b"NSTEP1 0 59 1 2 3 4 59000 6 7 58 5800 0 0 0 0 0\n"
        self.hit = b"NSTEP1 2 1 1 2 3 4 500 6 7 1 1000 0 0 0 0 0\n"
        self.gpu = b"NSTEP1 5 1 1 2 3 4 5 6 7 1 100 80 350000 3000 130 0\n"

    def test_host_intervals_and_gpu_samples_are_separate(self):
        r = timings(self.plain + self.hit + self.gpu, 317)
        self.assertEqual((r["measured"], r["event_samples"]), (61, 1))
        miss, hit, first = r["groups"]
        self.assertEqual(miss["mean_host_us"]["callback"], 1.)
        self.assertIsNone(miss["mean_stream_us"])
        self.assertAlmostEqual(miss["mean_gap_us"], .1)
        self.assertTrue(hit["hit"])
        self.assertEqual(first["mean_stream_us"]["fullk"], 350)
        self.assertTrue(first["rollover"])

    def test_submission_is_nested_and_all_rows_use_one_version(self):
        def extend(row, spans):
            return row.replace(b"NSTEP1", b"NSTEP2").rstrip() + b" " + spans + b"\n"

        a = extend(self.plain, b"3 295 118 5900 59")
        b = extend(self.gpu, b"4 1 1 2 1")
        c = extend(self.hit, b"0 1 1 0 0")
        r = timings(a + b + c, 317)
        self.assertAlmostEqual(r["groups"][0]["mean_issue_us"]["copy_index"], .1)
        self.assertAlmostEqual(r["groups"][-1]["mean_issue_us"]["read_frame"], .004)
        self.assertEqual(r["groups"][-1]["mean_stream_us"]["fullk"], 350)
        for bad in (self.gpu, extend(self.gpu, b"5 1 1 2 1"), extend(self.gpu, b"0 1 1 1 3"),
                    extend(self.gpu, b"4 1 1 2"), extend(self.gpu, b"0 0 0 0 0"),
                    extend(self.gpu, b"0 0 0 1 -1")):
            with self.assertRaises(ValueError):
                timings(a + bad + c, 317)

    def test_check_denominators_and_malformed_telemetry(self):
        for row in (b"", self.gpu + self.gpu, self.gpu.replace(b" 5 1 ", b" 1 1 "),
                    self.gpu.replace(b"350000", b"0"), self.gpu.replace(b"130 0", b"130 5"),
                    self.gpu.replace(b"100 80", b"-100 80"), self.gpu.replace(b"1 100", b"0 100"),
                    self.gpu.replace(b"NSTEP1", b"NSTEP2")):
            with self.assertRaises(ValueError):
                timings(self.plain + self.hit + row, 317)


if __name__ == "__main__":
    unittest.main()
