"""NSHAPE1, offline RATE1/RATE2 and opt-in CPU binary checks."""

import copy
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "tools")]
import bench_panel_rate as rate
import test_bench_panel_rate as panel
import test_gb202_geo1_rates as pair
from experiments.gb202 import geo1_rates as rates


class ShapeRecordTests(unittest.TestCase):
    def setUp(self):
        # Reuse the fake process and socket without rediscovering RATE1's tests.
        self.panel = panel.PanelTests()
        self.addCleanup(self.panel.doCleanups)
        self.panel.setUp()
        self.panel.spawn.side_effect = self.worker
        self.shape_fault = None

    def worker(self, command, cwd, **kwargs):
        child = self.panel.worker(command, cwd, **kwargs)
        finish = child.communicate.side_effect
        if "--shape-report" not in command:
            return child
        self.assertEqual(command.count("--shape-report"), 1)
        self.assertNotIn("--experimental-gb202geo1", command)
        self.assertNotIn("--compact", command)
        rows, cols = self.panel.profile["rows"], self.panel.profile["cols"]
        batch = int("--batch" in command)
        controlled = int(
            any(flag in command for flag in ("--inference-state", "--inference-pipe"))
        )
        pipe = int("--inference-pipe" in command)
        timing = int("--attempt-timing" in command)
        record = (
            f"NSHAPE1 {rows} {cols} {batch} {controlled} {pipe} {timing}\n".encode()
        )
        if self.shape_fault == "missing":
            record = b""
        elif self.shape_fault == "duplicate":
            record *= 2
        elif self.shape_fault == "conflict":
            record = record.replace(b"6016", b"5120")

        def shaped(timeout):
            output, other = finish(timeout)
            return record + output, other

        child.communicate.side_effect = shaped
        return child

    def report(self, mode, attempts=866, requested=True):
        exe = self.panel.work / "synthetic"
        exe.write_bytes(b"on")
        self.panel.rate_attempts = attempts
        self.panel.extra_output = pair.trace(attempts) if mode == "T" else b""
        flags = ["--batch"] if mode == "B" else ["--controlled", "--pipe"]
        if mode == "T":
            flags.append("--attempt-timing")
        if requested:
            flags.append("--shape-report")
        with patch.object(rate.time, "perf_counter", side_effect=[10.0, 16.1]):
            return self.panel.run_cli(
                rate,
                "--miner",
                exe,
                "--experimental-gb202geo1",
                "--seconds",
                6,
                "--warmup",
                2,
                *flags,
            )

    def test_bct_shape_record_matches_final_profile_and_mode(self):
        for mode in "BCT":
            with self.subTest(mode=mode):
                report = self.report(mode)
                self.assertIs(report["shape_report"], True)
                sample = report["samples"][0]
                self.assertEqual(
                    sample["worker_shape_record"],
                    {
                        "rows": 1536,
                        "cols": 6016,
                        "batch": mode == "B",
                        "controlled": mode != "B",
                        "pipe": mode != "B",
                        "timing": mode == "T",
                    },
                )
                self.assertIs(sample["worker_shape_record_verified"], True)
                self.assertIs(sample["independent_shape_proof"], False)
                self.assertEqual(
                    sample["shape_evidence"],
                    "experimental_direct_profile_and_exact_tile_counters",
                )
                self.assertEqual(sample["checked_tiles"], 866 * 72192)
                rates.validate_report(report, mode, rates.GEO1, True, pair.HASHES[1])

    def test_missing_duplicate_and_conflicting_records_are_rejected(self):
        for fault in ("missing", "duplicate", "conflict"):
            self.shape_fault = fault
            with (
                self.subTest(fault=fault),
                self.assertRaisesRegex(ValueError, "NSHAPE1"),
            ):
                self.report("B")

    def test_parser_rejects_bad_shape_and_mode(self):
        valid = b"NSHAPE1 1536 6016 1 0 0 0\n"
        self.assertEqual(
            rate.shape_record(valid, 1536, 6016, True, False, False, False),
            {
                "rows": 1536,
                "cols": 6016,
                "batch": True,
                "controlled": False,
                "pipe": False,
                "timing": False,
            },
        )
        for output in (
            b"",
            valid * 2,
            b"NSHAPE2 1536 6016 1 0 0 0\n",
            b"NSHAPE1 1536 5120 1 0 0 0\n",
            b"NSHAPE1 1536 6016 0 0 0 0\n",
            b"NSHAPE1 1536 6016 x 0 0 0\n",
            b"NSHAPE1 1536 6016 2 0 0 0\n",
            valid + b" " + valid,
            valid.replace(b"1536", b"1_536"),
            valid.replace(b"1 0 0 0", b"+1 0 0 -0"),
            b"NPROG1 10 0 -2\n" + valid,
        ):
            with self.subTest(output=output), self.assertRaises(ValueError):
                rate.shape_record(output, 1536, 6016, True, False, False, False)

    def test_shape_report_requires_explicit_experimental_mode(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.panel.run_cli(rate, "--miner", __file__, "--shape-report", "--batch")
        self.panel.spawn.assert_not_called()
        self.panel.socket.assert_not_called()

    def test_old_output_is_unchanged_and_unsolicited_record_rejected(self):
        report = self.report("B", requested=False)
        self.assertNotIn("shape_report", report)
        self.assertNotIn("worker_shape_record", report["samples"][0])
        self.assertNotIn("worker_shape_record_verified", report["samples"][0])
        self.panel.extra_output = b"NSHAPE1 1536 6016 1 0 0 0\n"
        with (
            patch.object(rate.time, "perf_counter", side_effect=[10.0, 16.1]),
            self.assertRaisesRegex(ValueError, "NSHAPE1"),
        ):
            rate.measure(
                __file__, 6, 0, 6016, rows=1536, batch=True, experimental_gb202geo1=True
            )

    def test_rate2_checks_worker_evidence_even_with_correct_counters(self):
        good = self.report("T")
        for field, value in (
            ("rows", 1024),
            ("cols", 5120),
            ("batch", 0),
            ("pipe", 1),
            ("controlled", False),
            ("timing", False),
            ("extra", 1),
        ):
            bad = copy.deepcopy(good)
            bad["samples"][0]["worker_shape_record"][field] = value
            with self.subTest(field=field), self.assertRaises(rates.RateError):
                rates.validate_report(bad, "T", rates.GEO1, True, pair.HASHES[1])
        for flags in ({}, {"shape_report": False}, {"shape_report": 1}):
            bad = copy.deepcopy(good)
            del bad["shape_report"]
            bad.update(flags)
            with self.subTest(flags=flags), self.assertRaises(rates.RateError):
                rates.validate_report(bad, "T", rates.GEO1, True, pair.HASHES[1])
        for key in ("worker_shape_record", "worker_shape_record_verified"):
            bad = copy.deepcopy(good)
            del bad["samples"][0][key]
            with self.subTest(key=key), self.assertRaises(rates.RateError):
                rates.validate_report(bad, "T", rates.GEO1, True, pair.HASHES[1])
        for unverified in (1, False):
            good["samples"][0]["worker_shape_record_verified"] = unverified
            with self.assertRaises(rates.RateError):
                rates.validate_report(good, "T", rates.GEO1, True, pair.HASHES[1])

    def test_mirrored_series_and_duplicate_with_different_metadata(self):
        paths = [[], []]
        for side in (0, 1):
            for i, (mode, count) in enumerate(
                zip(pair.MODES, pair.COUNTS[side], strict=True)
            ):
                data = (
                    self.report(mode, count)
                    if side
                    else pair.panel_report(0, mode, count)
                )
                path = self.panel.work / f"{side}-{i}.json"
                path.write_text(json.dumps(data))
                paths[side].append(path)
        result = rates.analyze(*paths, *pair.HASHES)
        self.assertTrue(result["passed"])
        self.assertTrue(
            all("worker_shape_record" not in r for r in result["baseline"]["reports"])
        )
        checks = result["candidate"]["reports"]
        self.assertEqual(
            [r["worker_shape_record"]["timing"] for r in checks],
            [False, False, True, True, False, False],
        )
        self.assertTrue(all(r["worker_shape_record_verified"] is True for r in checks))

        off = json.loads(paths[0][0].read_text())
        off["shape_report"] = True
        off["samples"][0].update(
            worker_shape_record={**checks[0]["worker_shape_record"], "cols": 5120},
            worker_shape_record_verified=True,
        )
        with self.assertRaises(rates.RateError):
            rates.validate_report(off, "B", rates.BASELINE, False, pair.HASHES[0])
        duplicate = json.loads(paths[1][0].read_text())
        del duplicate["shape_report"]
        del duplicate["samples"][0]["worker_shape_record"]
        del duplicate["samples"][0]["worker_shape_record_verified"]
        paths[1][-1].write_text(json.dumps(duplicate))
        with self.assertRaisesRegex(rates.RateError, "duplicate measurement"):
            rates.analyze(*paths, *pair.HASHES)


class NativeShapeTests(unittest.TestCase):
    def test_real_native_emits_once_and_off_binary_rejects_opt_in(self):
        on, off = (os.environ.get("NEURO_SHAPE1_" + k) for k in ("ON", "OFF"))
        if not on and not off:
            self.skipTest("set NEURO_SHAPE1_ON and NEURO_SHAPE1_OFF to CPU builds")
        self.assertTrue(on and off, "both CPU builds are required")
        self.assertNotEqual(Path(on).resolve(), Path(off).resolve())
        work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        profile = work / "profile.json"
        profile.write_text(
            json.dumps(
                {
                    "pool_host": "127.0.0.1",
                    "pool_port": 1,
                    "tls": False,
                    "wallet": "synthetic",
                    "worker": "test",
                    "device": 0,
                    "backend": "cpu",
                    "rows": 256,
                    "cols": 512,
                    "journal": "missing-parent/job.ledger",
                }
            )
        )

        def invoke(exe, *flags):
            run = subprocess.run(
                [
                    Path(exe).resolve(strict=True),
                    "--config",
                    profile,
                    "--cpu",
                    "--progress",
                    *flags,
                ],
                cwd=work,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=10,
                env=dict(os.environ, NEURO_MAX_SECONDS="1", NEURO_MAX_ATTEMPTS="1"),
                check=False,
            )
            self.assertEqual(run.returncode, 2, run.stdout)
            self.assertNotIn(b"mining.authorize", run.stdout)
            return run.stdout

        for exe in (off, on):
            ordinary = invoke(exe)
            self.assertIn(b"parent directory must already exist", ordinary)
            self.assertNotIn(b"NSHAPE", ordinary)
        for ctrl in (False, True):
            flags = ["--inference-state", "test.state"] if ctrl else []
            output = invoke(on, "--shape-report", *flags)
            self.assertIn(b"parent directory must already exist", output)
            record = rate.shape_record(output, 256, 512, False, ctrl, False, False)
            self.assertIs(record["controlled"], ctrl)
        refused = invoke(off, "--shape-report")
        self.assertNotIn(b"NSHAPE", refused)
        self.assertIn("Неизвестный параметр".encode(), refused)


if __name__ == "__main__":
    unittest.main()
