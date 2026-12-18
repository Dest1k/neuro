"""Synthetic fixtures only. No miner or network required."""
import base64
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import struct
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import capture_panel_receipts as trial
import inference_control

UUID = "GPU-12345678-0000-1111-2222-123456789abc"
CARD = f"0, {UUID}, 00000000:52:00.0, 589.12\n"
SRB = (b"GPU0  [1][0] [0000:00:02.0] : intel [iGPU: disabled by default]\n"
       b"GPU1  [CUDA][0] [0000:52:00.0] : nvidia [blackwell]\n")


class Socket:
    def __init__(self, packets):
        self.packets = iter(packets)
        self.replies = []

    def makefile(self, mode):
        return io.BytesIO(json.dumps(dict(id=1, method="mining.authorize",
                                        params=dict(wallet=trial.WALLET))).encode() + b"\n")

    def sendall(self, line):
        self.replies.append(json.loads(line))

    def settimeout(self, seconds):
        pass

    def recv(self, size):
        return next(self.packets)


def share(request, data):
    return json.dumps(dict(id=request, method="mining.submit",
                           params=dict(job_id=trial.JOB["job_id"],
                                       plain_proof=base64.b64encode(data).decode()))).encode() + b"\n"


def no_in_window_receipts(link, seconds, folder, **kwargs):
    (folder / "receipt_ns.json").write_bytes(b'{"acknowledged_frames":2}')
    return []


class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.exe = self.work / "miner"
        self.exe.write_bytes(b"fixture")
        self.enterContext(patch.dict(trial.os.environ, {}, clear=True))
        self.inventory = self.enterContext(patch.object(trial.subprocess, "run"))
        self.inventory.return_value.stdout = CARD
        self.enterContext(patch.object(trial.socket, "socket", side_effect=AssertionError("network")))
        self.enterContext(patch.object(trial.subprocess, "Popen", side_effect=AssertionError("miner")))

    def test_fragmented_frame_and_late_receipt(self):
        first = share(2, bytes(100))
        second = share(3, gzip.compress(bytes([9]) * 100))
        sock = Socket([first[:3], first[3:], second, b""])
        with patch.object(trial.time, "perf_counter_ns", side_effect=[
                0, 0, 100, 100, 1_000_000_001, 1_000_000_001, 20_100_000_000,
                20_200_000_000, 20_200_000_000]):
            rows = trial.capture(sock, 20, self.work, drain=True)
        self.assertEqual(len(rows), 1)
        self.assertEqual([r.get("id") for r in sock.replies], [1, None, 2, 3])
        self.assertEqual(gzip.decompress((self.work / "p000.gz").read_bytes()), bytes(100))
        self.assertFalse((self.work / "p001.gz").exists())
        sidecar = json.loads((self.work / "receipt_ns.json").read_bytes())
        self.assertEqual(sidecar["receipt_ns"], [1_000_000_001])
        self.assertEqual(sidecar["acknowledged_frames"], 2)
        self.assertEqual(sidecar["raw_sha256"], [rows[0][1]])

    def test_receive_boundary_coalesced_frames_and_rotated_header(self):
        stop = 20_000_000_000
        payloads = [share(i + 2, bytes([i]) * 100) for i in range(4)]
        sock = Socket([payloads[0], payloads[1] + payloads[2], payloads[3]])
        # An absolute clock above 2**53 ns must not round the last admitted ns.
        start = 1 << 56
        ticks = [0, 0, 0, 1, stop - 1, stop - 1, stop, stop]
        with patch.object(trial.time, "perf_counter_ns", side_effect=[start + t for t in ticks]):
            rows = trial.capture(sock, 20, self.work, header="AB" * 76)
        sidecar = json.loads((self.work / "receipt_ns.json").read_bytes())
        self.assertEqual([row[0] for row in rows], [0, 20, 20])
        self.assertEqual(sidecar["start_ns"], start)
        self.assertEqual(sidecar["window_ns"], stop)
        self.assertEqual(sidecar["receipt_ns"], [0, stop - 1, stop - 1])
        self.assertEqual(sidecar["header"], "ab" * 76)
        self.assertEqual(sidecar["target"], trial.JOB["target"])
        self.assertEqual(sock.replies[1]["params"]["header"], sidecar["header"])
        self.assertEqual([r.get("id") for r in sock.replies], [1, None, 2, 3, 4, 5])
        self.assertFalse((self.work / "p003.gz").exists())

    def test_receipt_and_frame_limits_during_shutdown(self):
        # Synthetic frames exercise capture only. Each packet fits one recv.
        stop = 20_000_000_000
        submissions = [share(i + 2, struct.pack("<6Q", 1536, 5120, 4096, 128, 32, i))
                       for i in range(513)]
        for inside, late, error in ((384, 128, None), (384, 129, "frame limit reached"),
                                    (385, 0, "receipt limit reached")):
            with self.subTest(inside=inside, late=late):
                folder = self.work / f"{inside}-{late}"
                folder.mkdir()
                packets, ticks = [], [0]
                for frames, stamp in ((submissions[:inside], stop - 1),
                                      (submissions[inside:inside + late], stop)):
                    for offset in range(0, len(frames), 64):
                        packets.append(b"".join(frames[offset:offset + 64]))
                        self.assertLessEqual(len(packets[-1]), 65536)
                        ticks.extend((ticks[-1], stamp))
                sock = Socket(packets + [b""])
                timing = folder / "receipt_ns.json"
                with patch.object(trial.time, "perf_counter_ns", side_effect=ticks + [stop, stop]):
                    if error:
                        with self.assertRaisesRegex(ValueError, error):
                            trial.capture(sock, 20, folder, compact=True, drain=True)
                        self.assertFalse(timing.exists())
                    else:
                        rows = trial.capture(sock, 20, folder, compact=True, drain=True)
                        self.assertEqual(len(rows), 384)
                        saved = json.loads(timing.read_bytes())
                        self.assertEqual(saved["acknowledged_frames"], 512)
                        self.assertEqual(saved["receipt_ns"], [stop - 1] * 384)
                self.assertEqual(len(list(folder.glob("p*.gz"))), 384)
                # Skip both handshake messages. The overflow frame has no ACK.
                self.assertEqual([r["id"] for r in sock.replies[2:]],
                                 list(range(2, 2 + 384 + min(late, 128))))

    def test_malformed_header_before_launch(self):
        for bad in ("aa" * 75, "ff" * 75 + "  ", "ZZ" * 76):
            with self.assertRaises(ValueError):
                trial.trial("n", "miner", 20, self.work / "unused", header=bad)
        self.assertFalse((self.work / "unused").exists())

    def test_repeated_raw_proof_under_different_compression(self):
        sock = Socket([share(2, bytes(100)) + share(3, gzip.compress(bytes(100)))])
        with self.assertRaisesRegex(ValueError, "repeated proof"):
            trial.capture(sock, 20, self.work)

    def test_reject_trailing_oversize_or_truncated_gzip(self):
        small = gzip.compress(bytes(100))
        for data in (small[:-1], small + b"bad", gzip.compress(bytes(trial.MAX_RAW + 1))):
            with self.assertRaises(ValueError):
                trial.decode(base64.b64encode(data))

    def test_invalid_timer_cannot_disable_the_worker_bound(self):
        for mode, seconds in (("n", 118), ("s", 121), ("n", 19)):
            with self.assertRaises(ValueError):
                trial.trial(mode, self.work, seconds, self.work / "unused")
        self.assertFalse((self.work / "unused").exists())

    def test_compact_uses_same_base_account_and_separate_journal(self):
        trial.command("n", "miner", 15555, self.work, batch=True)
        original = (self.work / "profile.json").read_bytes()
        cmd = trial.command("n", self.exe, 15555, self.work, batch=True, compact=True)
        self.assertEqual(cmd, [self.exe, "--config", "profile.json", "--compact", "--batch"])
        self.assertEqual((self.work / "profile.json").read_bytes(), original)
        with patch.object(trial.socket, "socket") as listener, patch.object(trial.subprocess, "Popen") as start, \
                patch.object(trial, "capture", side_effect=no_in_window_receipts) as capture:
            listener.return_value.__enter__.return_value.getsockname.return_value = ("127.0.0.1", 15555)
            proc = start.return_value.__enter__.return_value
            proc.wait.return_value = proc.poll.return_value = 0
            with self.assertRaisesRegex(ValueError, "journal"):
                trial.trial("n", self.exe, 20, self.work / "missing", batch=True, compact=True)

            def launch(command, cwd, **kwargs):
                self.assertEqual(command, cmd)
                self.assertEqual((Path(cwd) / "profile.json").read_bytes(), original)
                (Path(cwd) / "probe.ledger.compact1536").write_bytes(b"fixture")
                return start.return_value

            start.side_effect = launch
            trial.trial("n", self.exe, 20, self.work / "compact", batch=True, compact=True)
            self.assertTrue(capture.call_args.kwargs["compact"])
            self.assertEqual(json.loads((self.work / "compact/manifest.json").read_bytes()), ["n", 20, []])
            meta = json.loads((self.work / "compact/trial.json").read_bytes())
            self.assertEqual((meta["run_mode"], meta["batch"], meta["progress"]), ("standalone", True, False))
            self.assertFalse((self.work / "compact/progress.log").exists())

    @staticmethod
    def progress(controlled=True, timing=False):
        duty = 1000 if controlled else -2
        step = 1536 * 5120 // 128
        lines = [f"NPROG1 1000000000 0 {-1 if controlled else -2}"]
        if controlled:
            lines.append("NRESUME1 71 1010000000 1001000000 0")
        lines.extend(f"NPROG1 {1_000_000_000 + i * 100_000_000} {i * step} {duty}" for i in range(1, 230))
        attempts = 317 if timing else 230
        if timing:
            lines += ["NSTEP1 0 59 1 2 3 4 59000 6 7 59 5800 0 0 0 0 0",
                      "NSTEP1 2 1 1 2 3 4 500 6 7 1 1000 0 0 0 0 0",
                      "NSTEP1 6 1 1 2 3 4 5 6 7 0 0 80 350000 3000 130 9000"]
        lines.append(f"1 {attempts} {attempts * step} 2 2 2 0 0 0")
        return ("\n".join(lines) + "\n").encode()

    def test_controlled_heartbeat_keeps_single_worker_alive_until_exit(self):
        folder = self.work / "controlled"
        sent = []
        heartbeat = threading.Event()
        original = inference_control.Writer.send

        def send(writer, action):
            seq = original(writer, action)
            sent.append(action.permille)
            if sent.count(1000) > 1:
                heartbeat.set()
            return seq

        self.inventory.return_value.stdout = CARD.replace("0, GPU", "2, GPU")
        with patch.object(trial.socket, "socket") as listener, patch.object(trial.subprocess, "Popen") as start, \
                patch.object(trial, "capture", side_effect=no_in_window_receipts), \
                patch.object(inference_control.Writer, "send", send):
            listener.return_value.__enter__.return_value.getsockname.return_value = ("127.0.0.1", 15555)
            proc = start.return_value.__enter__.return_value
            proc.wait.return_value = proc.poll.return_value = 0

            def launch(cmd, cwd, stdout, env, **kwargs):
                self.assertEqual(cmd, [self.exe, "--config", "profile.json", "--compact", "--progress",
                                       "--inference-state", "rate.state", "--drain-events"])
                self.assertEqual(env["CUDA_VISIBLE_DEVICES"], UUID)
                self.assertEqual(env["NEURO_MAX_SECONDS"], "23")
                work = Path(cwd)
                self.assertEqual(json.loads((work / "profile.json").read_bytes())["device"], 0)
                self.assertTrue(heartbeat.wait(2))
                self.assertEqual((work / "rate.state").read_bytes().split()[3:], [b"1000", b"0"])
                (work / "probe.ledger.compact1536").write_bytes(b"fixture")
                stdout.write(self.progress())
                return start.return_value

            start.side_effect = launch
            trial.trial("n", self.exe, 20, folder, compact=True, controlled=True, device=2)
            self.assertEqual(start.call_count, 1)
            self.assertTrue(proc.wait.called)
        self.assertEqual(sent[0], 0)
        self.assertTrue(all(v == 1000 for v in sent[1:-1]))
        self.assertEqual(sent[-1], 0)
        self.assertNotIn("CUDA_VISIBLE_DEVICES", trial.os.environ)
        self.assertEqual((folder / "progress.log").read_bytes(), self.progress())
        meta = json.loads((folder / "trial.json").read_bytes())
        self.assertEqual((meta["run_mode"], meta["progress"], meta["batch"]), ("controlled", True, False))
        self.assertEqual(meta["gpu"]["uuid"], UUID)
        self.assertEqual(meta["gpu"]["index"], 2)
        self.assertEqual(meta["manifest_sha256"], hashlib.sha256((folder / "manifest.json").read_bytes()).hexdigest())
        self.assertEqual(meta["timing_sha256"], hashlib.sha256((folder / "receipt_ns.json").read_bytes()).hexdigest())
        self.assertFalse(meta["attempt_timing"])
        self.assertNotIn("pipe", meta)
        self.assertNotIn("attempt_profile", meta)
        self.assertEqual(meta["stdout_sha256"], hashlib.sha256(self.progress()).hexdigest())
        self.assertEqual(meta["executable_sha256"], hashlib.sha256(b"fixture").hexdigest())
        self.assertFalse((folder / "profile.json").exists())

    def test_pipe_heartbeat_after_authorization_and_until_exit(self):
        folder = self.work / "pipe"
        writer = inference_control.InferencePipe()
        original = writer.send
        heartbeat = threading.Event()
        sock = Socket([share(2, bytes(100)) + share(3, bytes(100)), b""])

        def send(action):
            seq = original(action)
            if seq == 2:
                # Authorization succeeded, but the job has not yet started.
                self.assertEqual(len(sock.replies), 1)
                with self.assertRaises(RuntimeError):
                    _ = writer.reader
            if seq >= 3:
                heartbeat.set()
            return seq

        def launch(cmd, cwd, stdin, stdout, **kwargs):
            self.assertEqual(cmd, [self.exe, "--config", "profile.json", "--compact", "--progress",
                                   "--inference-pipe", "--drain-events", "--attempt-timing"])
            self.assertFalse((Path(cwd) / "rate.state").exists())
            self.reader = self.enterContext(os.fdopen(os.dup(stdin), "rb"))
            (Path(cwd) / "probe.ledger.compact1536").write_bytes(b"fixture")
            stdout.write(self.progress(timing=True).replace(
                b"NRESUME1 71", b"NDRAIN1 1 1000000001 0 0 0 1000000002\nNRESUME1 2"))
            return start.return_value

        def wait(timeout):
            self.assertTrue(heartbeat.wait(2))
            return 0

        with patch.object(trial.socket, "socket") as listener, patch.object(trial.subprocess, "Popen") as start, \
                patch.object(inference_control, "InferencePipe", return_value=writer), \
                patch.object(writer, "send", side_effect=send), \
                patch.object(trial.time, "perf_counter_ns", side_effect=[0, 0, 21_000_000_000,
                                                                        21_000_000_000, 21_000_000_000]):
            local = listener.return_value.__enter__.return_value
            local.getsockname.return_value = ("127.0.0.1", 15555)
            local.accept.return_value[0].__enter__.return_value = sock
            start.side_effect = launch
            proc = start.return_value.__enter__.return_value
            proc.wait.side_effect = wait
            proc.poll.return_value = 0
            trial.trial("n", self.exe, 20, folder, compact=True, controlled=True, pipe=True, attempt_timing=True)
        self.assertFalse(writer.active)
        meta = json.loads((folder / "trial.json").read_bytes())
        self.assertTrue(meta["pipe"])
        self.assertFalse(meta["pipe_closed_at_exit"])
        frames = [line.split()[2:] for line in self.reader.read().splitlines()]
        self.assertGreaterEqual(len(frames), 3)
        self.assertEqual(len(frames), meta["pipe_sequence"])
        self.assertEqual(frames[0], [b"1", b"0", b"1"])
        for i, frame in enumerate(frames[1:], 2):
            self.assertEqual(frame, [str(i).encode(), b"1000", b"0"])

    def test_pipe_failure_before_first_grant_aborts_capture(self):
        folder = self.work / "aborted"
        writer = inference_control.InferencePipe()
        sock = Socket([])
        with patch.object(trial.socket, "socket") as listener, patch.object(trial.subprocess, "Popen") as start, \
                patch.object(inference_control, "InferencePipe", return_value=writer):
            local = listener.return_value.__enter__.return_value
            local.getsockname.return_value = ("127.0.0.1", 15555)
            local.accept.return_value[0].__enter__.return_value = sock
            # The fake child holds no reader. The first grant must fail.
            proc = start.return_value.__enter__.return_value
            proc.poll.return_value = None
            with self.assertRaises(OSError):
                trial.trial("n", self.exe, 20, folder, compact=True, controlled=True, pipe=True)
            proc.terminate.assert_called_once()
        self.assertFalse(writer.active)
        self.assertEqual(len(sock.replies), 1)
        self.assertFalse((folder / "manifest.json").exists())
        self.assertFalse((folder / "trial.json").exists())

    def test_pipe_requires_typed_sequence_and_no_worker_disconnect(self):
        for seq in (True, 1, 70, 2**63):
            with self.assertRaises(ValueError):
                trial.progress_bytes(self.progress(), 20, True, True, 2, pipe_sequence=seq)
        with self.assertRaises(ValueError):
            trial.progress_bytes(self.progress(False), 20, True, False, 2, pipe_sequence=71)
        closed = self.progress().replace(b"1 230 ", b"NPIPE1 CLOSED 23900000001\n1 230 ")
        with self.assertRaises(ValueError):
            trial.progress_bytes(closed, 20, True, True, 2, pipe_sequence=71)

    def test_progress_evidence_cannot_switch_modes_or_hide_lost_grant(self):
        active = self.progress()
        batch = self.progress(False)
        self.assertGreater(trial.progress_bytes(batch, 20, True, False, 2)["process_progress"]["attempts"], 0)
        for raw, controlled in ((batch, True), (active, False),
                                (active.replace(b"NRESUME1", b"missing"), True),
                                (active.replace(b"NRESUME1 71", b"NRESUME1 0"), True),
                                (active.replace(b" 1000\n", b" 0\n", 1), True),
                                (active.replace(b"NRESUME1", b"NDRAIN1 70 1 0 0 0 2\nNRESUME1"), True),
                                (active.replace(b" 2 2 2 0 0 0", b" 2 2 1 1 0 0"), True)):
            with self.subTest(controlled=controlled), self.assertRaises(ValueError):
                trial.progress_bytes(raw, 20, True, controlled, 2)
        with self.assertRaisesRegex(ValueError, "counters"):
            trial.progress_bytes(active, 20, True, True, 1)

    def test_timing_evidence_requires_explicit_mode_and_counts_hits(self):
        active = self.progress(timing=True)
        cmd = trial.command("n", self.exe, 15555, self.work, compact=True, controlled=True, attempt_timing=True)
        self.assertEqual(cmd[-2:], ["--drain-events", "--attempt-timing"])
        report = trial.progress_bytes(active, 20, True, True, 2, attempt_timing=True)
        profile = report["attempt_profile"]
        self.assertEqual(profile["measured"], 61)
        self.assertEqual([(g["hit"], g["events"]) for g in profile["groups"]],
                         [(False, False), (True, False), (True, True)])
        self.assertEqual(profile["groups"][-1]["mean_stream_us"]["winner"], 9)
        with self.assertRaisesRegex(ValueError, "timing data"):
            trial.progress_bytes(active, 20, True, True, 2)
        with self.assertRaisesRegex(ValueError, "hit count"):
            trial.progress_bytes(active.replace(b" 2 2 2 0 0 0", b" 1 1 1 0 0 0"),
                                 20, True, True, 1, attempt_timing=True)

    def test_srb_matches_physical_pci_instead_of_cuda_ordinal(self):
        folder = self.work / "vendor"
        self.inventory.side_effect = [SimpleNamespace(stdout=CARD), SimpleNamespace(stdout=SRB)]
        with patch.object(trial.socket, "socket") as listener, patch.object(trial.subprocess, "Popen") as start, \
                patch.object(trial, "capture", side_effect=no_in_window_receipts):
            listener.return_value.__enter__.return_value.getsockname.return_value = ("127.0.0.1", 15555)
            trial.trial("s", self.exe, 20, folder)
            cmd = start.call_args.args[0]
            self.assertEqual(cmd[cmd.index("--gpu-id") + 1], "1")
            self.assertNotIn("CUDA_VISIBLE_DEVICES", start.call_args.kwargs["env"])
        self.assertEqual(self.inventory.call_args.args[0], [self.exe, "--list-devices"])
        self.assertLessEqual(self.inventory.call_args.kwargs["timeout"], 15)
        meta = json.loads((folder / "trial.json").read_bytes())
        self.assertEqual((meta["run_mode"], meta["srb_id"]), ("srb", 1))
        self.assertEqual(meta["argv"][-3:], ["bench.log", "--gpu-id", "1"])

    def test_srb_reject_ambiguous_mismatched_or_non_cuda_selection(self):
        gpu = trial.physical_gpu(0)
        for output, expected in ((SRB, 0), (SRB + SRB, None), (SRB.replace(b"[CUDA]", b"[0]"), None),
                                 (SRB.replace(b"0000:52", b"0001:52"), 1)):
            self.inventory.return_value.stdout = output
            with self.assertRaisesRegex(ValueError, "PCI"):
                trial.srb_device(self.exe, self.work, gpu, expected)

    def test_invalid_launch_before_io(self):
        for mode, flags in (("s", dict(controlled=True, compact=True)), ("s", dict(progress=True)),
                            ("s", dict(pipe=True)), ("n", dict(pipe=True)),
                            ("n", dict(compact=True, batch=True, pipe=True)),
                            ("n", dict(compact=True, controlled=True, pipe=1)),
                            ("n", dict(controlled=True)), ("n", dict(controlled=True, compact=True, batch=True)),
                            ("n", dict(compact=True, batch=True, attempt_timing=True)),
                            ("n", dict(device=-1)), ("n", dict(device=True)), ("n", dict(srb_id=1)),
                            ("s", dict(srb_id="0,1")), ("n", dict(expected_sha256="0" * 64))):
            with self.subTest(flags=flags), self.assertRaises(ValueError):
                trial.trial(mode, self.exe, 20, self.work / "unused", **flags)
        self.inventory.assert_not_called()
        with patch.dict(trial.os.environ, CUDA_VISIBLE_DEVICES="another"):
            with self.assertRaisesRegex(ValueError, "conflicting CUDA mask"):
                trial.trial("n", self.exe, 20, self.work / "unused")
        self.assertFalse((self.work / "unused").exists())

    def test_compact_forbids_srb_unbatched_and_other_shapes(self):
        for mode, batch in (("s", True), ("s", False), ("n", False)):
            with self.assertRaises(ValueError):
                trial.trial(mode, "miner", 20, self.work / "unused", batch=batch, compact=True)
        self.assertFalse((self.work / "unused").exists())
        raw = struct.pack("<5Q", 1536, 5120, 4096, 128, 32) + bytes(8)
        self.assertEqual(trial.decode(base64.b64encode(raw), compact=True)[1], len(raw))
        wrong = struct.pack("<5Q", 1024, 8192, 4096, 128, 32) + bytes(8)
        with self.assertRaisesRegex(ValueError, "compact"):
            trial.decode(base64.b64encode(gzip.compress(wrong)), compact=True)

    def test_loopback_arguments_and_base_profile(self):
        vendor = trial.command("s", "vendor", 14444, self.work)
        self.assertIn("127.0.0.1:14444", vendor)
        miner = trial.command("n", "miner", 14444, self.work)
        self.assertIn("--wide", miner)
        self.assertNotIn("--batch", miner)
        self.assertIn("--batch", trial.command("n", "miner", 14444, self.work, batch=True))
        with self.assertRaises(ValueError):
            trial.trial("s", Path("unused"), 62, self.work / "unused", batch=True)
        self.assertFalse((self.work / "unused").exists())
        cfg = json.loads((self.work / "profile.json").read_bytes())
        self.assertEqual((cfg["pool_host"], cfg["rows"], cfg["cols"]), ("127.0.0.1", 1024, 1024))
