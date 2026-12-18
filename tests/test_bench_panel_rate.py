"""CPU-only panel contract checks. No sockets, miners or CUDA."""
import base64
import gzip
import hashlib
import io
import json
import os
import struct
import sys
import tempfile
import unittest
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import bench_panel_rate as rate
import test_miner_loopback as loop


def capture(rows, cols, root):
    shape = struct.pack("<5Q", rows, cols, 4096, 128, 32)
    raw = shape + bytes(32 * 1032 + 8 + 32 * 8) + struct.pack("<Q", rows * 4) + bytes([root]) * 32
    return base64.b64encode(gzip.compress(raw, mtime=0))


class PanelTests(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.socket = self.enterContext(patch("socket.socket"))
        listener = self.socket.return_value.__enter__.return_value
        listener.getsockname.return_value = ("127.0.0.1", 15001)
        listener.accept.side_effect = lambda: (MagicMock(), None)
        self.spawn = self.enterContext(patch("subprocess.Popen", side_effect=self.worker))
        self.enterContext(patch.object(rate, "notify", return_value=nullcontext()))
        self.serve_frames = loop.serve
        self.served = self.enterContext(patch.object(loop, "serve", return_value=[]))
        self.wrong_count = self.missing_ledger = False
        self.extra_output = b""
        self.rate_attempts = 2

    def worker(self, command, cwd, **kwargs):
        config = json.loads((cwd / command[2]).read_bytes())
        self.profile = config
        wide, compact = "--wide" in command, "--compact" in command
        suffix = ".compact1536" if compact else ".wide8192" if wide else ""
        if not self.missing_ledger:
            (cwd / (config["journal"] + suffix)).write_bytes(b"fixture")
        count = int(kwargs["env"]["NEURO_MAX_ATTEMPTS"] or self.rate_attempts)
        rows, cols = (1536, 5120) if compact else (config["rows"], 8192 if wide else config["cols"])
        tiles = count * rows * cols // 128
        if self.wrong_count:
            tiles //= 2
        tail = f"{count} {count} {count} 0 0 0" if config["worker"] == "loopback" else "0 0 0 0 0 0"
        if "--inference-pipe" in command:
            self.pipe_reader = self.enterContext(os.fdopen(os.dup(kwargs["stdin"]), "rb"))
        child = MagicMock(returncode=0)
        child.poll.return_value = None
        child.__enter__.return_value = child

        def finish(timeout):
            child.poll.return_value = 0
            prefix = b""
            seconds = int(kwargs["env"]["NEURO_MAX_SECONDS"])
            if "--progress" in command:
                end_ns = (seconds + 1) * 1_000_000_000 - 50_000_000
                prefix = (f"NPROG1 1000000000 0 -2\nNPROG1 3050000000 {tiles // 2} -2\n"
                          f"NPROG1 {end_ns} {tiles} -2\n").encode()
            if "--drain-events" in command:
                if "--inference-pipe" in command:
                    self.assertFalse((cwd / "rate.state").exists())
                    prefix = b"NDRAIN1 1 1010000000 0 0 0 1010000001\n"
                else:
                    frame = (cwd / command[command.index("--inference-state") + 1]).read_bytes()
                    self.assertEqual(frame.split()[3], b"1000")
                    prefix = b""
                prefix += b"NRESUME1 2 1050000000 1040000000 0\n"
                for i in range(10 * seconds):
                    completed = (0 if i < 10 else 1 if i < 30 else 2) * tiles // 2
                    prefix += f"NPROG1 {1000000000 + i * 100000000} {completed} 1000\n".encode()
            return prefix + self.extra_output + f"1 {count} {tiles} {tail}\n".encode(), None

        child.communicate.side_effect = finish
        return child

    def run_cli(self, module, *args):
        buf = io.StringIO()
        with patch.object(sys, "argv", ["test", *map(str, args)]), redirect_stdout(buf):
            module.main()
        return json.loads(buf.getvalue())

    def measure(self, rows, wide=False):
        with patch.object(rate.time, "perf_counter", side_effect=[10., 15.]):
            return rate.measure(__file__, 5, 0, 8192, wide=wide, rows=rows)

    def test_warmup_uses_deltas_inside_the_worker_window(self):
        with patch.object(rate.time, "perf_counter", side_effect=[10., 17.]):
            result = self.run_cli(rate, "--miner", __file__, "--compact", "--batch",
                                  "--seconds", "5", "--warmup", "2")
        self.assertIn("--progress", self.spawn.call_args.args[0])
        sample = result["samples"][0]
        self.assertEqual(sample["attempts"], 2)
        steady = sample["steady"]
        self.assertEqual((steady["attempts"], steady["checked_tiles"]), (1, 61440))
        self.assertEqual((steady["start_s"], steady["end_s"], steady["samples"]), (2.05, 4.95, 2))
        self.assertAlmostEqual(steady["th_s"], 32212254720 / 2.9e12)
        with self.assertRaisesRegex(ValueError, "warmup"):
            rate.measure(__file__, 5, 0, 8192, warmup=4)
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.run_cli(rate, "--miner", __file__, "--compact", "--batch", "--seconds", 5, "--warmup", -1)
        self.assertEqual(self.spawn.call_count, 1)

    def test_isolated_controlled_compact_issues_live_grant(self):
        with patch.object(rate.time, "perf_counter", side_effect=[10., 15.]):
            result = self.run_cli(rate, "--miner", __file__, "--compact", "--controlled",
                                  "--seconds", "5", "--warmup", "2")
        self.assertTrue(result["controlled"])
        self.assertFalse(result["batch"] or result["pipe"])
        self.assertEqual(self.spawn.call_args.kwargs["stdin"], rate.subprocess.DEVNULL)
        sample = result["samples"][0]["steady"]
        self.assertEqual(sample["attempts"], 1)
        for args in (["--batch", "--warmup", 2], []):
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                self.run_cli(rate, "--miner", __file__, "--compact", "--controlled", *args)
        self.assertEqual(self.spawn.call_count, 1)

    def test_pipe_waits_for_worker_and_releases_reader(self):
        writer = rate._control().InferencePipe()

        def ready(*args):
            self.assertEqual(writer.sequence, 1)
            with self.assertRaises(RuntimeError):
                _ = writer.reader
            return nullcontext()

        with (patch.object(rate.time, "perf_counter", side_effect=[10., 15.]),
              patch.object(rate._control(), "InferencePipe", return_value=writer),
              patch.object(rate, "notify", side_effect=ready)):
            result = self.run_cli(rate, "--miner", __file__, "--compact", "--controlled",
                                  "--seconds", "5", "--warmup", "2", "--pipe")
        cmd = self.spawn.call_args.args[0]
        self.assertEqual(cmd[-3:], ["--progress", "--inference-pipe", "--drain-events"])
        self.assertNotIn("--inference-state", cmd)
        self.assertFalse(writer.active)
        sample = result["samples"][0]
        self.assertTrue(result["pipe"] and sample["pipe"])
        self.assertFalse(sample["pipe_closed_at_exit"])
        self.assertEqual(sample["steady"]["attempts"], 1)
        fields = [line.split()[2:] for line in self.pipe_reader]
        self.assertEqual(fields[0], [b"1", b"0", b"1"])
        self.assertEqual(len(fields), sample["pipe_sequence"])
        self.assertGreaterEqual(len(fields), 2)
        for seq, frame in enumerate(fields[1:], 2):
            self.assertEqual(frame, [str(seq).encode(), b"1000", b"0"])

    def test_pipe_rejects_noncontrolled_before_io(self):
        with self.assertRaisesRegex(ValueError, "controlled"):
            rate.measure(__file__, 5, 0, 8192, pipe=True)
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.run_cli(rate, "--miner", __file__, "--cols", 8192, "--pipe")
        self.spawn.assert_not_called()
        self.socket.assert_not_called()

    def test_only_clean_exit_can_explain_a_broken_heartbeat(self):
        for rc, failure in ((None, BrokenPipeError()), (1, BrokenPipeError()),
                            (0, BlockingIOError()), (0, BrokenPipeError())):
            proc, writer = MagicMock(), MagicMock()
            proc.poll.return_value = rc
            writer.send.side_effect = [2, failure]
            expect = (nullcontext() if rc == 0 and isinstance(failure, BrokenPipeError)
                      else self.assertRaisesRegex(RuntimeError, "heartbeat"))
            with (self.subTest(rc=rc, failure=failure),
                  patch.object(rate.threading, "Thread",
                               side_effect=lambda target: SimpleNamespace(start=target, join=lambda: None)),
                  patch.object(rate.threading, "Event") as stop, expect):
                stop.return_value.wait.side_effect = [False, True]
                with rate._heartbeat(writer, proc) as status:
                    pass
                self.assertTrue(status["pipe_closed_at_exit"])

    def test_rate_allows_only_optional_empty_startup_hold_before_valid_resume(self):
        progress = b"".join(f"NPROG1 {1_000_000_000+i*100_000_000} {61440*i} 1000\n".encode()
                            for i in range(50))
        hold = b"NDRAIN1 1 900 0 0 0 910\n"
        grant = b"NRESUME1 3 1200 1000 0\n"

        def check(events, seq=3):
            return rate.steady_work(events + progress, 5, 2, 1536, 5120, 61440 * 50,
                                    controlled=True, pipe_sequence=seq)
        self.assertEqual(check(hold + grant), check(grant))
        with self.assertRaises(ValueError):
            rate.steady_work(hold + grant + progress + b"NPIPE1 CLOSED 6050000000\n",
                             5, 2, 1536, 5120, 61440 * 50, controlled=True, pipe_sequence=3)
        for bad in (hold + hold + grant, grant + hold, hold.replace(b" 1 ", b" 2 ") + grant,
                    hold.replace(b"0 0 0", b"1 2 3") + grant, hold.replace(b"910", b"899") + grant,
                    hold.replace(b"910", b"2000") + grant, grant.replace(b" 3 ", b" 1 "),
                    grant.replace(b" 3 ", b" 4 ")):
            with self.subTest(events=bad), self.assertRaises(ValueError):
                check(bad)
        with self.assertRaises(ValueError):
            check(hold + grant, None)

    def test_lost_grant_and_missing_resume_fail_full_duty(self):
        data = b"NPROG1 1000000000 0 -1\nNPROG1 1200000000 61440 0\n"
        for raw in (data, data.replace(b" 0\n", b" 1000\n")):
            with self.assertRaises(ValueError):
                rate.steady_work(raw, 5, 2, 1536, 5120, 122880, controlled=True)

    def test_no_credit_for_stalled_or_invalid_progress(self):
        start = b"NPROG1 1000000000 0 -2\nNPROG1 3000000000 61440 -2\n"
        end = b"NPROG1 5950000000 61440 -2\n"

        def parse(data):
            return rate.steady_work(data, 5, 2, 1536, 5120, 122880)

        self.assertEqual(parse(start + end)["th_s"], 0)
        for data in (b"", start, start + end + end, end + start,
                     start + end.replace(b"-2", b"1000"),
                     start + end.replace(b"61440", b"0"),
                     start + end.replace(b"61440", b"61439"),
                     start + end.replace(b"61440", b"184320"),
                     start + end.replace(b"5950", b"5500")):
            with self.subTest(data=data), self.assertRaises(ValueError):
                parse(data)

    def test_cuda_panels_and_proof_shape(self):
        for rows in (1024, 2048, 4096, 8192):
            with self.subTest(rows=rows), tempfile.TemporaryDirectory() as work:
                sample = self.measure(rows)
                self.assertEqual((self.profile["rows"], self.profile["cols"]), (rows, 8192))
                self.assertEqual(sample["checked_tiles"], 2 * rows * 8192 // 128)
                self.assertAlmostEqual(sample["th_s"], 2 * rows * 8192 * 4096 / 5e12)
                args = SimpleNamespace(rows=rows, cols=8192, backend="cuda", device=0,
                                       miner=__file__, wide=False, reclaim=False, timeout=5)
                _, result = loop.run(args, Path(work), loop.time.monotonic() + 5)
                self.assertEqual(result["tiles"], sample["checked_tiles"])
                self.assertEqual(self.served.call_args.args[-2:], (8192, rows))
                encoded = capture(rows, 8192, 1)
                self.assertEqual(loop.decode(encoded, 8192, rows)[1]["root_a"], "01" * 32)
                with self.assertRaises(ValueError):
                    loop.decode(encoded, 8192, 2048 if rows == 1024 else 1024)

    def test_geo1_requires_explicit_mode_and_checks_wire_shape(self):
        args = SimpleNamespace(rows=1536, cols=6016, backend="cuda", device=0, miner=__file__,
                               wide=False, batch=True, reclaim=False, timeout=5)
        self.assertFalse(loop.valid_mode(args))
        args.experimental_gb202geo1 = True
        self.assertTrue(loop.valid_mode(args))
        _, result = loop.run(args, self.work, loop.time.monotonic() + 5)
        self.assertEqual(result["tiles"], 144384)
        self.assertTrue(self.served.call_args.kwargs["experimental_gb202geo1"])
        encoded = capture(1536, 6016, 1)
        self.assertEqual(loop.decode(encoded, 6016, 1536, True)[1]["root_a"], "01" * 32)
        with self.assertRaises(ValueError):
            loop.decode(encoded, 6016, 1536)
        with self.assertRaises(ValueError):
            loop.decode(capture(1536, 5120, 1), 6016, 1536, True)
        args.batch = False
        self.assertFalse(loop.valid_mode(args))
        args.reclaim = True
        self.assertTrue(loop.valid_mode(args))
        for args.rows, args.cols in [(1536, 5120), (3072, 6016), (1536, 6144), (1024, 6016)]:
            self.assertFalse(loop.valid_mode(args))

    def test_geo1_rates_across_bct(self):
        for experimental in (False, True):
            for mode in ("B", "C", "T"):
                with self.subTest(experimental=experimental, mode=mode):
                    self.check_pair(experimental, mode)

    def check_pair(self, experimental, mode):
        shape = "--experimental-gb202geo1" if experimental else "--compact"
        flags = ["--batch"] if mode == "B" else ["--controlled", "--pipe"]
        cols, per = (6016, 72192) if experimental else (5120, 61440)
        path = "experimental_direct_profile" if experimental else "compact_preset"
        # Attempts 257 and 258. Only the first is sampled and starts a new series.
        self.rate_attempts = 258
        self.extra_output = b""
        if mode == "T":
            flags.append("--attempt-timing")
            self.extra_output = (
                b"NSTEP2 0 1 1 2 3 400 90000 6 7 0 0 0 0 0 0 0 200 50 100 100 40000\n"
                b"NSTEP2 5 1 1 2 3 400 92000 6 7 1 1300 100 60000 300 200 0 200 50 100 100 40000\n"
            )
        digest = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
        with patch.object(rate.time, "perf_counter", side_effect=[10., 16.]):
            result = self.run_cli(rate, "--miner", __file__, "--expected-sha256", digest, shape,
                                  "--seconds", 6, "--warmup", 2, *flags)
        command = self.spawn.call_args.args[0]
        self.assertEqual((self.profile["rows"], self.profile["cols"]),
                         (1536, 6016) if experimental else (1024, 1024))
        self.assertEqual("--compact" in command, not experimental)
        self.assertNotIn("--experimental-gb202geo1", command)
        self.assertEqual("--batch" in command, mode == "B")
        self.assertEqual("--inference-pipe" in command, mode != "B")
        self.assertEqual("--attempt-timing" in command, mode == "T")
        sample, = result["samples"]
        self.assertEqual(result["executable_sha256"], digest)
        for obj in (result, sample):
            self.assertIs(obj["experimental_gb202geo1"], experimental)
            self.assertIs(obj["batch"], mode == "B")
            self.assertIs(obj["controlled"], mode != "B")
            self.assertIs(obj["pipe"], mode != "B")
        self.assertEqual((sample["rows"], sample["cols"]), (1536, cols))
        self.assertEqual((sample["profile_rows"], sample["profile_cols"]),
                         (self.profile["rows"], self.profile["cols"]))
        self.assertEqual(sample["launch_path"], path)
        self.assertEqual(sample["shape_evidence"], path + "_and_exact_tile_counters")
        self.assertFalse(sample["independent_shape_proof"])
        self.assertEqual(sample["expected_tiles_per_attempt"], per)
        self.assertEqual(sample["checked_tiles"], 258 * per)
        self.assertEqual(sample["configured_seconds"], 6)
        self.assertEqual(sample["steady"]["warmup_seconds"], 2)
        self.assertEqual(sample["steady"]["attempts"], 129)
        self.assertEqual(sample["steady"]["checked_tiles"], 129 * per)
        self.assertAlmostEqual(sample["th_s"], 258 * per * 128 * 4096 / 6e12)
        self.assertEqual("timing" in sample, mode == "T")
        self.assertEqual("nstep_lines" in sample, mode == "T")
        if mode == "T":
            self.assertEqual(sample["nstep_lines"], self.extra_output.decode().splitlines())
            self.assertEqual(sample["timing"]["measured"], 2)
            self.assertEqual(sample["timing"]["event_samples"], 1)
            self.assertEqual(sample["timing"]["groups"][1]["mean_stream_us"]["fullk"], 60.)

    def test_rate_rejects_mismatched_measurement_mode(self):
        for args, extra, reason in [
            (["--batch"], b"NDRAIN1 1 10 0 0 0 11\n", "control"),
            (["--batch"], b"NSTEP2 0\n", "timing"),
            (["--controlled"], b"NSTEP2 0\n", "timing"),
            (["--controlled", "--attempt-timing"], b"", "NSTEP"),
        ]:
            self.extra_output = extra
            self.rate_attempts = 258
            with self.subTest(args=args, extra=extra), \
                    patch.object(rate.time, "perf_counter", side_effect=[10., 15.]), \
                    self.assertRaisesRegex(ValueError, reason):
                self.run_cli(rate, "--miner", __file__, "--experimental-gb202geo1",
                             "--seconds", 5, "--warmup", 2, *args)

    def test_rate_checks_binary_before_and_after(self):
        exe = self.work / "fixture"
        exe.write_bytes(b"before")
        args = ["--miner", exe, "--experimental-gb202geo1", "--batch", "--seconds", 5]
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.run_cli(rate, *args, "--expected-sha256", "0" * 64)
        self.socket.assert_not_called()
        self.spawn.assert_not_called()

        def change(*args, **kwargs):
            exe.write_bytes(b"after")
            return self.worker(*args, **kwargs)

        self.spawn.side_effect = change
        with patch.object(rate.time, "perf_counter", side_effect=[10., 15.]), \
                self.assertRaisesRegex(RuntimeError, "miner changed"):
            self.run_cli(rate, *args)
        self.spawn.assert_called_once()

    def test_geo1_rate_rejects_shape_substitution_before_launch(self):
        self.assertFalse(rate.supported(1536, 6016, False, True, False))
        self.assertTrue(rate.supported(1536, 5120, False, True, False))
        self.assertTrue(rate.supported(1536, 6016, False, True, False, experimental_gb202geo1=True))
        for rows, cols in ((1536., 6016), (1536, 6016.)):
            with self.assertRaises(ValueError):
                rate.measure(__file__, 5, 0, cols, rows=rows, batch=True, experimental_gb202geo1=True)
        for flags in (["--compact", "--batch"], ["--wide", "--batch"], ["--rows", 1024, "--batch"],
                      ["--rows", 3072, "--batch"], ["--cols", 5120, "--batch"],
                      ["--batch", "--cols", 6016, 5120], [],
                      ["--batch", "--controlled", "--warmup", 2]):
            with self.subTest(flags=flags), self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                self.run_cli(rate, "--miner", __file__, "--experimental-gb202geo1", *flags)
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            self.run_cli(rate, "--miner", __file__, "--rows", 1536, "--cols", 6016, "--batch")
        self.spawn.assert_not_called()
        self.socket.assert_not_called()

    def test_geo1_rate_rejects_bad_counter_evidence(self):
        self.wrong_count = True
        with self.assertRaisesRegex(RuntimeError, "tile count"):
            rate.measure(__file__, 5, 0, 6016, rows=1536, batch=True, experimental_gb202geo1=True)

    def test_wide_still_uses_base_profile(self):
        self.measure(1024, wide=True)
        self.assertEqual((self.profile["rows"], self.profile["cols"]), (1024, 1024))
        with self.assertRaises(ValueError):
            self.measure(2048, wide=True)

    def test_batch_rate_explicit_and_wide(self):
        for wide in (False, True):
            with self.subTest(wide=wide), patch.object(rate.time, "perf_counter", side_effect=[10., 15.]):
                result = self.run_cli(rate, "--miner", __file__, "--cols", 8192, "--seconds", 5,
                                      "--batch", *(["--wide"] if wide else []))
                self.assertTrue(result["batch"] and result["samples"][0]["batch"])
                self.assertEqual(self.spawn.call_args.args[0].count("--batch"), 1)
                self.assertEqual(self.profile["cols"], 1024 if wide else 8192)
                self.assertEqual(self.profile["journal"], "job.ledger")
                self.assertNotIn("batch", self.profile)

    def test_compact_rate_and_exact_tile_check(self):
        for flags in (["--compact"], ["--rows", 1536, "--cols", 5120]):
            with self.subTest(flags=flags), patch.object(rate.time, "perf_counter", side_effect=[10., 15.]):
                result = self.run_cli(rate, "--miner", __file__, "--seconds", 5, "--batch", *flags)
                sample = result["samples"][0]
                self.assertEqual((sample["rows"], sample["cols"]), (1536, 5120))
                self.assertEqual(sample["checked_tiles"], 2 * 61440)
                self.assertEqual((self.profile["rows"], self.profile["cols"]),
                                 (1024, 1024) if "--compact" in flags else (1536, 5120))
                command = self.spawn.call_args.args[0]
                self.assertNotIn("--wide", command)
                self.assertEqual("--compact" in command, "--compact" in flags)
                self.assertIn("--batch", command)
        self.wrong_count = True
        with patch.object(rate.time, "perf_counter", side_effect=[10., 15.]), self.assertRaises(RuntimeError):
            rate.measure(__file__, 5, 0, 5120, rows=1536, compact=True, batch=True)

    def test_batch_rollover_and_reclaim_checker_contract(self):
        def replay(conn, wallet, deadline, state, cols, rows, *, count, receipt_ms, experimental_gb202geo1=False):
            self.assertIs(experimental_gb202geo1, width == 6016)
            self.assertEqual(count, expected)
            self.assertEqual(state is not None, reclaim)
            frames = [dict(method="mining.authorize", params=dict(wallet=wallet, type="v2"))]
            for i in range(1, count + 1):
                params = dict(job_id=loop.JOB["job_id"], plain_proof=capture(rows, cols, i).decode())
                frames.append(dict(method="mining.submit", params=params))
            conn.recv.side_effect = [(json.dumps(dict(frame, jsonrpc="2.0", id=i)) + "\n").encode()
                                     for i, frame in enumerate(frames, 1)]
            times = [10_000_000_000 + i * 1_250_000 for i in range(count + 1)]

            def paused(readers, writers, errors, timeout):
                self.assertEqual(readers, [conn])
                self.assertEqual(conn.sendall.call_count, 3)  # Auth, job, first ACK.
                self.assertEqual(state.read_text().split()[2:], ["2", "0", "1"])
                return [], [], []

            with (patch.object(loop.time, "perf_counter_ns", side_effect=times),
                  patch("select.select", side_effect=paused) as wait):
                proofs = self.serve_frames(conn, wallet, deadline, state, cols, rows,
                                           count=count, receipt_ms=receipt_ms,
                                           experimental_gb202geo1=experimental_gb202geo1)
            if reclaim:
                wait.assert_called_once()
                self.assertEqual(state.read_text().split()[2:], ["3", "1000", "0"])
            else:
                wait.assert_not_called()
            self.assertEqual(conn.sendall.call_count, count + 2)
            return proofs

        def checker(cmd, cwd, **kwargs):
            options = dict(zip(cmd[1::2], cmd[2::2], strict=True))
            self.assertEqual(options["--header-hex"], loop.HEADER)
            self.assertEqual(options["--nbits"], "0x1e080000")
            self.assertEqual(options["--cert-version"], "3")
            raw = base64.b64decode((cwd / options["--proof-base64-file"]).read_bytes(), validate=True)
            self.assertEqual(struct.unpack_from("<2Q", raw), (height, width))
            report = dict(verified=True, stage="verified", upstream_commit=loop.REFERENCE,
                          cert_version=3, nbits=loop.NBITS, proof_bytes=len(raw))
            return SimpleNamespace(returncode=0, stdout=json.dumps(report))

        geo = ["--experimental-gb202geo1", "--rows", 1536, "--cols", 6016]
        self.served.side_effect = replay
        for height, width, flags, reclaim in ((1024, 8192, ["--cols", 8192], False),
                                              (1024, 8192, ["--wide", "--cols", 8192], False),
                                              (1536, 6016, geo, False),
                                              (1536, 6016, geo, True),
                                              (1536, 5120, ["--compact"], False),
                                              (1536, 5120, ["--rows", 1536, "--cols", 5120], False),
                                              (1536, 5120, ["--compact"], True),
                                              (1536, 5120, ["--rows", 1536, "--cols", 5120], True)):
            expected = 2 if reclaim else 66
            mode = ["--reclaim"] if reclaim else ["--batch", "--rollover"]
            with self.subTest(flags=flags, mode=mode), patch("subprocess.run", side_effect=checker) as verify:
                target = self.work / (flags[0] + mode[0])
                result = self.run_cli(loop, "--miner", __file__, "--backend", "cuda",
                                      "--capture-dir", target, *mode, *flags)
                self.assertEqual(self.profile["journal"], "test.ledger")
                preset = "--wide" in flags or "--compact" in flags
                self.assertEqual((self.profile["rows"], self.profile["cols"]),
                                 (1024, 1024) if preset else (height, width))
                command = self.spawn.call_args.args[0]
                self.assertEqual("--compact" in command, "--compact" in flags)
                self.assertEqual("--wide" in command, "--wide" in flags)
                self.assertEqual(command.count("--batch"), int(not reclaim))
                self.assertEqual(command.count("--inference-state"), int(reclaim))
                self.assertEqual(command.count("--release-context"), int(reclaim))
                if reclaim:
                    self.assertEqual(command[command.index("--inference-state") + 1], self.served.call_args.args[3])
                self.assertEqual(result["batch"], not reclaim)
                self.assertEqual(result["loopback_acks"], expected)
                self.assertEqual(result["receipt_ms"], [1.25 * i for i in range(1, expected + 1)])
                self.assertEqual(result["tiles"], expected * height * width // 128)
                self.assertFalse(result["verified"])
                verify.assert_not_called()
                shape = geo if width == 6016 else ["--rows", height, "--cols", width]
                checked = self.run_cli(loop, "--verify-dir", target, "--reference", __file__,
                                       *shape, *([] if reclaim else ["--rollover"]))
                self.assertTrue(checked["passed"])
                self.assertEqual(checked["proofs"], result["proofs"])
                self.assertNotIn("receipt_ms", checked)
                self.assertEqual(verify.call_count, expected)

    def test_invalid_compact_combinations_before_launch(self):
        for module, extra in ((rate, []), (loop, ["--backend", "cuda", "--capture-dir", self.work])):
            for flags in (["--compact"], ["--compact", "--batch", "--wide"],
                          ["--compact", "--batch", "--cols", 8192], ["--rows", 1536, "--cols", 5120],
                          ["--rows", 1536, "--cols", 8192, "--batch"], ["--cols", 5120, "--batch"]):
                with self.subTest(flags=flags), self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                    self.run_cli(module, "--miner", __file__, *extra, *flags)
        for panel in (["--compact"], ["--rows", 1536, "--cols", 5120]):
            for backend, flags in (("cpu", ["--batch"]), ("cpu", ["--reclaim"]),
                                   ("cuda", ["--reclaim", "--batch"]), ("cuda", ["--reclaim", "--rollover"]),
                                   ("cuda", ["--reclaim", "--wide"])):
                with (self.subTest(panel=panel, backend=backend, flags=flags),
                      self.assertRaises(SystemExit), redirect_stderr(io.StringIO())):
                    self.run_cli(loop, "--miner", __file__, "--capture-dir", self.work,
                                 "--backend", backend, *panel, *flags)
        self.socket.assert_not_called()
        self.spawn.assert_not_called()
        for rows, cols in ((1024, 5120), (1536, 8192)):
            with self.assertRaises(ValueError):
                loop.decode(capture(rows, cols, 1), cols, rows)

    def test_batch_rejects_mixed_or_protected_work_before_launch(self):
        for flags in (["--cols", 8192, 4096], ["--cols", 8192, "--rows", 2048]):
            with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                self.run_cli(rate, "--miner", __file__, "--batch", *flags)
        for flags in (["--cols", 8192], ["--backend", "cuda", "--cols", 4096],
                      ["--backend", "cuda", "--cols", 8192, "--reclaim"],
                      ["--backend", "cuda", "--cols", 8192, "--rows", 4096]):
            with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                self.run_cli(loop, "--miner", __file__, "--capture-dir", self.work, "--batch", *flags)
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            self.run_cli(loop, "--verify-dir", self.work, "--reference", __file__, "--backend", "cuda",
                         "--cols", 8192, "--batch")
        self.spawn.assert_not_called()
        self.socket.assert_not_called()

    def test_bad_arguments_rejected_before_launch(self):
        for module, extra in ((loop, ["--backend", "cuda", "--capture-dir", self.work]), (rate, [])):
            for combo in (["--rows", "4096", "--cols", "4096"], ["--rows", "8192", "--cols", "8192", "--wide"]):
                with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                    self.run_cli(module, "--miner", __file__, *extra, *combo)
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            self.run_cli(loop, "--miner", __file__, "--capture-dir", self.work, "--rows", 2048, "--cols", 8192)
        self.spawn.assert_not_called()
        self.socket.assert_not_called()

    def test_wrong_tiles_or_missing_ledger_fail(self):
        self.wrong_count = True
        with self.assertRaisesRegex(RuntimeError, "tile count"):
            self.measure(8192)
        self.wrong_count, self.missing_ledger = False, True
        with self.assertRaisesRegex(RuntimeError, "journal"):
            self.measure(2048)

    def test_rollover_requires_all_distinct_roots_across_the_boundary(self):
        cmd = ["--verify-dir", self.work, "--cols", 8192, "--reference", __file__, "--rollover"]
        for i in range(1, 66):
            (self.work / f"share{i}.b64").write_bytes(capture(1024, 8192, i))
        with patch.object(loop, "verify") as verify:
            with self.assertRaisesRegex(ValueError, "artifact"):
                self.run_cli(loop, *cmd)
            last = self.work / "share66.b64"
            last.write_bytes(capture(1024, 8192, 1))
            with self.assertRaisesRegex(ValueError, "duplicate"):
                self.run_cli(loop, *cmd)
            verify.assert_not_called()
            last.write_bytes(capture(1024, 8192, 66))
            result = self.run_cli(loop, *cmd)
            self.assertEqual(len(result["proofs"]), 66)
            self.assertEqual(verify.call_count, 66)

    def test_saved_artifacts_require_exact_rows_and_two_distinct_roots(self):
        for i in (1, 2):
            (self.work / f"share{i}.b64").write_bytes(capture(4096, 8192, i))
        cmd = ["--verify-dir", self.work, "--cols", 8192, "--reference", __file__]
        with patch.object(loop, "verify") as verify:
            with self.assertRaises(ValueError):
                self.run_cli(loop, *cmd)
            verify.assert_not_called()
            result = self.run_cli(loop, *cmd, "--rows", 4096)
            self.assertEqual((result["rows"], result["size"], result["cols"]), (4096, 4096, 8192))
            self.assertEqual(verify.call_count, 2)
            (self.work / "share2.b64").write_bytes(capture(4096, 8192, 1))
            with self.assertRaisesRegex(ValueError, "duplicate"):
                self.run_cli(loop, *cmd, "--rows", 4096)


if __name__ == "__main__":
    unittest.main()
