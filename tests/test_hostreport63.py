import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools/experiments/gb202/hostmarks47"))

import bench_panel_rate as rate
from host_report import timings
from test_bench_panel_rate import PanelTests
from test_read_host import MARKER, evidence, record

REAL_POPEN = subprocess.Popen


class HostReportTests(PanelTests):
    def profile_result(self, host):
        self.rate_attempts = 384
        self.extra_output = evidence(128) if host else b""
        with patch.object(rate.time, "perf_counter", side_effect=[10., 16.]):
            return self.run_cli(
                rate,
                "--miner", __file__,
                "--compact", "--controlled",
                "--seconds", "6", "--warmup", "2",
                *(["--attempt-timing"] if host else []),
            )

    def test_c_and_h_share_build_in_both_orders(self):
        first = self.profile_result(False)
        second = self.profile_result(True)
        self.assertEqual(first["executable_sha256"], second["executable_sha256"])
        for result in (first, second):
            sample = result["samples"][0]
            self.assertEqual(sample["steady"]["attempts"], 192)
        plain = first["samples"][0]
        self.assertNotIn("timing", plain)
        self.assertNotIn("host_profile", plain)
        host = second["samples"][0]
        self.assertEqual(host["host_profile"], "HOSTMARKS47")
        self.assertEqual(host["timing"]["profile"], "HOSTMARKS47")
        self.assertEqual(host["timing"]["measured"], 128)
        self.assertEqual(host["timing"]["event_samples"], 0)
        self.assertEqual(
            [(group["count"], group["gap_count"]) for group in host["timing"]["groups"]],
            [(126, 125), (2, 2)],
        )
        self.assertTrue(all(group["mean_stream_us"] is None for group in host["timing"]["groups"]))
        self.assertEqual(len(host["nstep_lines"]), 2)
        self.assertTrue(all(not line.startswith("NHOSTMARKS47") for line in host["nstep_lines"]))

    def test_h_reversed_is_the_same_report_contract(self):
        host_result = self.profile_result(True)
        plain_result = self.profile_result(False)
        self.assertEqual(host_result["executable_sha256"], plain_result["executable_sha256"])
        self.assertEqual(host_result["samples"][0]["timing"]["measured"], 128)
        self.assertNotIn("timing", plain_result["samples"][0])

    def test_progress_before_marker_is_allowed(self):
        result = timings(b"NPROG1 1 0 -2\n" + evidence(1), 257)
        self.assertEqual(result[0]["measured"], 1)

    def test_mixed_profile_output_is_rejected(self):
        variants = {
            "duplicate": MARKER + evidence(1),
            "wrong": evidence(1).replace(MARKER, b"NHOSTMARKS47 0\n"),
            "nstep1": evidence(1).replace(b"NSTEP2", b"NSTEP1"),
            "nstep_before": record(0, 1) + evidence(1),
            "mixed_t": MARKER + record(4, 1),
            "marker_only": MARKER,
            "truncated": evidence(1)[:-1],
            "text": evidence(1).decode(),
        }
        for name, data in variants.items():
            with self.subTest(name=name):
                with self.assertRaises((ValueError, TypeError)):
                    if name == "text":
                        timings(data, 257)
                    else:
                        timings(data, 257)

    def test_marker_without_timing_flag_is_rejected(self):
        self.rate_attempts = 258
        self.extra_output = MARKER
        with self.assertRaisesRegex(ValueError, "unexpected host profile"):
            rate.measure(__file__, 6, 0, 5120, rows=1536, compact=True,
                         controlled=True, timing=False, warmup=2)

    def test_expected_role_is_enforced(self):
        plain = evidence(1).split(b"\n", 1)[1]
        with self.assertRaisesRegex(ValueError, "missing HOSTMARKS47"):
            timings(plain, 257, expected="HOSTMARKS47")
        with self.assertRaisesRegex(ValueError, "unexpected HOSTMARKS47"):
            timings(evidence(1), 257, expected="NSTEP")
        with self.assertRaisesRegex(ValueError, "unknown profile role"):
            timings(evidence(1), 257, expected="OTHER")

    def test_tools_package_import(self):
        root = Path(__file__).resolve().parents[1]
        with patch("subprocess.Popen", REAL_POPEN):
            result = subprocess.run(
                [sys.executable, "-B", "-S", "-Werror", "-c", "import tools.bench_panel_rate"],
                cwd=root,
                capture_output=True,
                timeout=10,
            )
        self.assertEqual(result.returncode, 0, result.stderr.decode())

    def test_host_parser_remains_strict_for_plain_t(self):
        with self.assertRaises(ValueError):
            from experiments.gb202.hostmarks47.read_host import timings as strict_host
            strict_host(evidence(1).split(b"\n", 1)[1], 257)


if __name__ == "__main__":
    unittest.main()
