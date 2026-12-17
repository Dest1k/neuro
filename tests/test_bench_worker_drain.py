"""Replay synthetic host records. No CUDA, subprocess or networking."""
from contextlib import nullcontext
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import bench_worker_drain as drain
from bench_worker_drain import plain_summary, summary


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.log = Path(self.enterContext(tempfile.TemporaryDirectory())) / "output"
        self.text = ("NRESUME1 50 230 195 0\nNDRAIN1 51 310 242 248 290 312\n"
                     "NDRAIN1 52 340 242 248 290 341\nNRESUME1 54 650 620 290\n")
        self.frames = {50: (100, 102, 1000), 51: (265, 270, 0), 52: (320, 325, 0),
                       53: (530, 535, 0), 54: (600, 610, 1000), 55: (700, 701, 0)}
        self.requests = [(260, 51, 470)]

    def test_terminal_close_invalidates_worker_measurement(self):
        self.log.write_text(self.text + "NPIPE1 CLOSED 711\n")
        with self.assertRaises(ValueError):
            summary(self.log, self.frames, self.requests)

    def test_plain_plateau_and_return_never_claim_drain(self):
        requests = [(100, 51, 160_000_000)]
        frames = {51: (110, 130, 0), 52: (165_000_000, 170_000_000, 1000)}
        text = ("NPROG1 100 0 1000\nNPROG1 50000000 61440 0\n"
                "NPROG1 100000000 61440 0\nNPROG1 200000000 122880 1000\n")
        self.log.write_text(text)
        result = plain_summary(self.log, frames, requests)
        self.assertIsNone(result["drain_ok"])
        self.assertEqual(result["observed_plateaus"],
                         [dict(samples=2, held_tiles=61440, first_resumed_tiles=122880)])
        for bad in (text.replace("61440 0", "61440 10"),
                    text.replace("100000000 61440", "100000000 122880"),
                    text.replace("122880", "61440"),
                    text + self.text, text.replace("NPROG1 500", "NPROG2 500")):
            self.log.write_text(bad)
            with self.assertRaises(ValueError):
                plain_summary(self.log, frames, requests)
        self.log.write_text(text)
        frames[52] = (120_000_000, 130_000_000, 1000)
        with self.assertRaises(ValueError):
            plain_summary(self.log, frames, requests)

    def test_pipe_records_actual_sequences_and_includes_last_grant(self):
        writer = drain.PipeRecorder()
        gate = drain.RequestGate
        now = 1_000_000_000

        def sleep(delay):
            nonlocal now
            now += max(200_000_000, int(delay * 1e9))

        clock = SimpleNamespace(perf_counter_ns=lambda: now, monotonic=lambda: now / 1e9,
                                perf_counter=lambda: now / 1e9, sleep=sleep)

        def worker(cmd, cwd, stdin, stdout, **kwargs):
            self.assertEqual(cmd[3:7], ["--compact", "--progress", "--drain-events", "--inference-pipe"])
            self.assertNotIn("--inference-state", cmd)
            self.assertEqual((stdin, writer.sequence), (writer.reader, 1))
            self.reader = self.enterContext(os.fdopen(os.dup(stdin), "rb"))
            proc = MagicMock(pid=321)
            proc.__enter__.return_value = proc
            proc.poll.return_value = None

            def finish(timeout):
                self.assertTrue((cwd / "stop").exists())
                seq = next(s for s in writer.frames if s > 1 and not writer.frames[s][2]
                           and writer.frames[s - 1][2])
                start = writer.frames[seq][0]
                grant = writer.sequence
                resumed = writer.frames[grant][0]
                stdout.write((f"NDRAIN1 {seq} {start+10} {start-3} {start-2} {start-1} {start+20}\n"
                              f"NRESUME1 {grant} {resumed+20} {resumed+10} {start-1}\n"
                              "1 2 122880 0 0 0 0 0 0\n").encode())
                (cwd / "job.ledger.compact1536").write_bytes(b"fixture")
                proc.poll.return_value = 0
                return 0

            proc.wait.side_effect = finish
            return proc

        def ready(*args):
            with self.assertRaises(RuntimeError):
                _ = writer.reader
            return nullcontext()

        output = self.log.parent / "drain"
        with (patch.object(drain, "PipeRecorder", return_value=writer), patch.object(drain, "time", clock),
              patch.object(drain, "RequestGate", side_effect=lambda *a: gate(*a, clock=clock.perf_counter_ns)),
              patch.object(drain, "notify", side_effect=ready), patch("subprocess.Popen", side_effect=worker),
              patch("socket.socket") as sock):
            sock.return_value.__enter__.return_value.getsockname.return_value = ("127.0.0.1", 15001)
            result = drain.run(Path(__file__), 0, 1, output, pipe=True)
        self.assertFalse(writer.active)
        self.assertEqual(result["drain_ms"]["max"], 20 / 1e6)
        evidence = json.loads((output / "commands.json").read_bytes())
        self.assertTrue(evidence["drain_events"] and evidence["pipe"] and result["pipe"])
        self.assertEqual(evidence["commit_errors"], [])
        self.assertEqual(evidence["frames"], {str(s): list(frame) for s, frame in writer.frames.items()})
        actual = [(int(line.split()[2]), int(line.split()[3])) for line in self.reader]
        self.assertEqual(actual, [(s, frame[2]) for s, frame in writer.frames.items()])
        self.assertEqual(actual[-1][1], 1000)

    def test_missing_request_ack_cannot_use_heartbeat(self):
        self.log.write_text(self.text.replace("NDRAIN1 51 310 242 248 290 312\n", ""))
        with self.assertRaises(ValueError):
            summary(self.log, self.frames, self.requests)

    def test_pipe_requires_drain_events_before_io(self):
        with patch("socket.socket") as sock, self.assertRaisesRegex(ValueError, "drain events"):
            drain.run(Path(__file__), 0, 1, self.log, plain=True, pipe=True)
        sock.assert_not_called()
        self.assertFalse(self.log.exists())

    def test_times_start_at_ingress_and_include_inflight_work(self):
        self.log.write_text(self.text)
        result = summary(self.log, self.frames, self.requests)
        for key, ns in dict(publish=10, hold_seen=50, work_tail=30, drain=52,
                            idle_return=180, grant_to_done=50).items():
            self.assertEqual(result[key + "_ms"]["max"], ns / 1e6)

    def test_reject_early_grant_unknown_heartbeat_and_late_work(self):
        for text in (self.text.replace("620", "590"), self.text.replace("51 ", "62 "),
                     self.text.replace("620 290", "620 410"),
                     self.text.replace("290 341", "318 341"), self.text + self.text):
            self.log.write_text(text)
            with self.assertRaises((KeyError, ValueError)):
                summary(self.log, self.frames, self.requests)
        self.log.write_text(self.text)
        self.frames[52] = (320, 325, 1000)
        with self.assertRaises(ValueError):
            summary(self.log, self.frames, self.requests)


if __name__ == "__main__":
    unittest.main()
