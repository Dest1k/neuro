"""Simulated scheduler and workers, real private pipes. Only scratch logs touch disk."""
from contextlib import contextmanager, nullcontext
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import bench_fleet_window as fleet
from fleet_phase_energy import summarize_phase_energy
from inference_control import InferencePipe
from verify_fleet_window import Limits, verify_window


class WindowTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        replacements = dict(
            os=SimpleNamespace(geteuid=lambda: 1000, environ={}), sys=SimpleNamespace(platform="linux"),
            time=SimpleNamespace(monotonic=lambda: self.ns / 1e9, perf_counter_ns=lambda: self.ns,
                                 sleep=self.tick),
            Peer=self.peer, Writer=self.writer, InferencePipe=self.channel,
            read_metrics=self.metrics, ThreadPoolExecutor=self.executor,
            subprocess=SimpleNamespace(Popen=self.spawn, TimeoutExpired=subprocess.TimeoutExpired,
                                       STDOUT=-2, DEVNULL=-3))
        self.enterContext(patch.multiple(fleet, **replacements))
        self.enterContext(patch("socket.socket", side_effect=AssertionError("unexpected network")))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("unexpected subprocess")))

    def simulate(self, fault="healthy", *, first_token_events=False, drain_events=False, **panel):
        self.fault = fault
        self.drain_events = drain_events
        self.attempt_timing = panel.get("attempt_timing", False)
        self.root = self.base / fault
        self.ns, self.end, self.index = 0, 0, -1
        self.workers, self.events = [], []
        self.pipe, self.channels = panel.get("pipe", False), []
        self.devices = panel.pop("devices", [0, 1])
        self.releases, self.generated = [], 0
        return fleet.run_window(self.root, __file__, self.devices, self.request, self.guard, "fixture",
                                first_token_events=first_token_events, drain_events=drain_events,
                                limits={"itl_ms": 10}, **panel)

    @contextmanager
    def executor(self, max_workers):
        self.assertEqual(max_workers, 1)
        try:
            yield SimpleNamespace(submit=lambda request, *args: request(*args))
        finally:
            self.events.append(("http-exit", self.index, (self.root / "stop").exists()))

    def request(self, i, events=()):
        self.index = i
        self.end = self.ns + 1_200_000_000
        starts = [240] * (2 if i in (3, 6) else 1)
        if self.fault.startswith("stagger") and i == 6:
            starts = [60, 600]
        batch = [dict(ok=True, itl_est_ms=10, ttft_ms=ms, start_ns=self.ns,
                      first_ns=self.ns + ms * 1_000_000, last_ns=self.end, done_ns=self.end)
                 for ms in starts]
        for row in batch:
            row.update(completion_tokens=4, chunks=2, chunk_ns=[row["first_ns"], row["last_ns"]])
            if self.fault.startswith("dispatch-") and i == 6:
                row["entry_ttft_ms"] = 999  # unverified value from the callback
        if self.fault.startswith("ids-"):
            for slot, row in enumerate(batch):
                row.update(request_id=f"{2*i+slot+1:032x}", request_id_confirmed=True,
                           http_status=200, finish_reason="stop")
            if self.fault == "ids-repeat" and i == 6:
                batch[1]["request_id"] = batch[0]["request_id"]
            if self.fault == "ids-missing" and i == 7:
                batch[0].pop("request_id")
                batch[0].pop("request_id_confirmed")
        self.releases = [(row["first_ns"], event) for row, event in zip(batch, events)]
        if self.fault == "missing-event" and i == 6:
            self.releases.pop()
        if self.fault == "partial-batch" and i == 6:
            batch.pop()
        return SimpleNamespace(done=lambda: self.ns >= self.end, result=lambda: batch)

    def guard(self, allowed):
        if self.fault == "lost-lease" and self.index == 4:
            raise RuntimeError("lease lost")

    def metrics(self, url, timeout):
        active = self.index == 4 and self.ns < self.end
        if self.fault == "missing" and active:
            return "vllm:num_requests_running 0\n"
        running = 2 if self.fault == "foreign" and active else 0
        if self.fault == "no-drain" and self.index == 4:
            running = 1
        if self.fault.startswith("stagger") and self.index == 6 and self.ns < self.end:
            running = 2 if self.end - self.ns <= 600_000_000 else 1
            self.generated += 1
        prompt = int(self.fault == "foreign-prefill" and len(self.workers) == 2)
        kv = .85 if self.fault == "pressure" and len(self.workers) == 2 else 0
        return (f"vllm:num_requests_running {running}\nvllm:num_requests_waiting 0\n"
                f"vllm:prompt_tokens_total {prompt}\nvllm:generation_tokens_total {self.generated}\n"
                f"vllm:inter_token_latency_seconds_count {self.generated}\n"
                f"vllm:inter_token_latency_seconds_sum {self.generated * .003}\n"
                f"vllm:kv_cache_usage_perc {kv}\n")

    def peer(self, work, device, cols, *, rows, panel_mode):
        self.panel = (rows, cols, panel_mode)
        self.tiles_per_attempt = rows * cols // 128
        work.mkdir()
        return nullcontext(SimpleNamespace(profile=work / "profile.json", receipts=[], error=None))

    def writer(self, path):
        device = int(path.parent.name)
        sequence = (device + 1) * 1000

        def send(action):
            nonlocal sequence
            sequence += 1
            worker = self.workers[self.devices.index(device)]
            worker.action, worker.sequence = action, sequence
            if action.reason == "abort":
                self.events.append(("abort", action.permille))
            return sequence

        @contextmanager
        def owned():
            try:
                yield writer
            finally:
                writer.send = lambda _: self.fail("control write after release")

        writer = SimpleNamespace(path=path, send=send)
        writer.owned = owned
        return writer

    def channel(self):
        writer = InferencePipe()
        self.channels.append(writer)
        return writer

    def attach(self, p, stdin):
        index = len(self.workers) - 1
        writer = self.channels[index]
        self.assertEqual(writer.reader, stdin)
        reader = p.reader = self.enterContext(os.fdopen(os.dup(stdin), "rb", buffering=0))
        os.set_blocking(reader.fileno(), False)
        initial = reader.read(256).split()
        self.assertEqual(initial[0], b"NIF1")
        self.assertEqual(initial[2:], [b"1", b"0", b"1"])
        p.action = fleet.Decision(0, True, "start")
        p.sequence = 1
        original = writer.send

        def send(action):
            with self.assertRaises(RuntimeError):
                _ = writer.reader
            self.assertTrue(all(w.ready for w in self.workers))
            if index == 1 and ((self.fault == "pipe-break-revoke" and action.reason == "request")
                               or (self.fault == "pipe-break-grant" and action.reason == "return")
                               or (self.fault == "pipe-break-stream" and self.index == 4)):
                reader.close()
            if (self.fault == "stagger-tp4-eof" and index == 3 and self.index == 5
                    and action.reason == "request"):
                reader.close()
            seq = original(action)
            data = reader.read(256).split()
            self.assertEqual(data[0], b"NIF1")
            self.assertEqual(list(map(int, data[2:])), [seq, action.permille, int(action.release)])
            self.assertEqual(seq, p.sequence + 1)
            p.action, p.sequence = action, seq
            return seq

        writer.send = send
        if self.fault == "pipe-handoff" and index == 1:
            def fail_handoff():
                raise OSError("handoff failed")
            writer.child_started = fail_handoff

    def spawn(self, cmd, *, cwd, stdout, **kwargs):
        if self.fault in ("partial-start", "partial-reap-failure") and len(self.workers) == 1:
            self.spawn_error = OSError("spawn failed")
            raise self.spawn_error
        self.assertEqual(cmd[cmd.index("--stop-file") + 1], self.root / "stop")
        self.assertEqual(cmd.count("--drain-events"), int(self.drain_events))
        self.assertEqual(cmd.count("--attempt-timing"), int(self.attempt_timing))
        self.assertEqual(cmd.count("--progress"), 1)
        self.assertEqual(cmd.count("--inference-pipe"), int(self.pipe))
        self.assertEqual(cmd.count("--inference-state"), int(not self.pipe))
        if not self.pipe:
            self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
            self.assertEqual(cmd[cmd.index("--inference-state") + 1], cwd / "state")
        p = SimpleNamespace(pid=100 + len(self.workers), returncode=None, tiles=0, log=stdout,
                            killed=False, terminated=False, waited=False, action=None,
                            waits=[], kills=0,
                            held=True, last=(0, 0, 0), observed=None)
        self.workers.append(p)
        if self.pipe:
            p.ready = False
            self.attach(p, kwargs["stdin"])

        def wait(timeout):
            if self.pipe:
                self.assertTrue(all(not w.active for w in self.channels))
                if not p.reader.closed:
                    self.assertEqual(p.reader.read(256), b"")
                    p.reader.close()
            p.waits.append(timeout)
            if hasattr(p, "interrupt"):
                self.assertTrue(0 <= timeout <= 3)
            else:
                self.assertEqual(timeout, 3)
            self.assertTrue((self.root / "stop").exists() or p.terminated)
            if p.pid == 100:
                first = self.fault in ("interrupt-wait", "interrupt-reap-failure")
                after_kill = self.fault == "interrupt-after-kill"
                if (first and len(p.waits) == 1) or (after_kill and len(p.waits) == 2):
                    self.ns += 2_000_000_000
                    p.interrupt = KeyboardInterrupt("wait interrupted")
                    raise p.interrupt
                stalled = self.fault == "hung" or self.fault.endswith("reap-failure")
                if after_kill or (stalled and not p.killed):
                    raise subprocess.TimeoutExpired("fake", timeout)
                if self.fault == "kill-error" and len(p.waits) == 1:
                    raise subprocess.TimeoutExpired("fake", timeout)
                if self.fault.endswith("reap-failure"):
                    raise OSError("cannot reap")
            p.waited = True
            p.returncode = -9 if p.killed else -15 if p.terminated else 0
            stdout.write((f"Сеанс завершён. Заданий 1, попыток {p.tiles // self.tiles_per_attempt}, "
                          f"тайлов {p.tiles}, найдено 0, отправлено 0, принято 0, отклонено 0, "
                          "устарело 0, без ответа 0.\n").encode("utf-8"))
            return p.returncode

        def kill():
            p.kills += 1
            if self.fault == "kill-error":
                raise OSError("kill failed")
            p.killed = True

        p.wait = wait
        p.poll = lambda: p.returncode
        p.kill = kill
        p.terminate = lambda: setattr(p, "terminated", True)
        return p

    def control_events(self, p, start):
        # One synchronous completion per active tick. Faults leave NPROG1 unchanged.
        fault = self.fault if p.pid == 101 and self.index == 4 else None
        seq = p.sequence
        if p.action.permille:
            admit, submit, done = (start + i * 1_000_000 for i in (1, 2, 3))
            if p.held and fault != "missing-resume":
                previous = start - 1_000_000 if fault == "busy-gap" else p.last[2]
                p.log.write(f"NRESUME1 {seq} {done} {admit} {previous}\n".encode())
            p.held = False
            p.last = admit, submit, done
        elif p.observed != seq:
            p.held = True
            if p.action.reason == "request":
                if fault == "missing-ack":
                    return
                if fault == "wrong-seq":
                    seq -= 1  # Previous positive grant, not the current request.
            seen, ack = start + 1_000_000, start + 2_000_000
            if (self.fault.startswith("stagger-tp4") and self.index == 6 and p.pid == 103
                    and p.action.reason == "request"):
                if self.fault == "stagger-tp4-missing":
                    return
                if self.fault == "stagger-tp4-rewind":
                    # The next NRESUME1 will agree with the reset within this epoch.
                    p.last = (0, 0, 0)
                ack += 4_000_000
            admit, submit, done = p.last
            p.log.write(f"NDRAIN1 {seq} {seen} {admit} {submit} {done} {ack}\n".encode())
            if (self.fault == "stagger-busy-after-decode" and self.index == 6 and p.pid == 101
                    and p.action.reason == "drain"):
                p.last = ack + 1, ack + 2, ack + 3
            if p.action.reason == "request" and fault == "busy-held":
                p.last = ack + 1, ack + 2, ack + 3
        p.observed = p.sequence

    def tick(self, dt):
        start = self.ns
        self.ns += round(dt * 1e9)
        for t, signal in self.releases:
            if t <= self.ns:
                signal.set()
        for p in self.workers:
            if p.waited:
                continue
            if self.pipe and p.sequence == 1:
                if p.pid == 101 and self.fault == "pipe-timeout":
                    continue
                if p.pid == 101 and self.fault == "pipe-delayed" and not getattr(p, "delayed", False):
                    p.delayed = True
                    continue
                p.ready = True
                # One device's startup trim expired during CUDA discovery.
                if p.pid == 101:
                    p.observed = 1
            if self.drain_events:
                self.control_events(p, start)
            duty = p.action.permille
            if duty or (self.fault == "bad-hold" and p.action.reason == "hold"):
                p.tiles += self.tiles_per_attempt
            if self.index == 4 and self.ns < self.end:
                if self.fault == "sample-loss":
                    continue
                if self.fault == "lost-duty":
                    duty = -1
            if self.pipe and p.sequence == 1 and p.pid == 101:
                duty = 1000 if self.fault == "pipe-early" else -1
            p.log.write(f"NPROG1 {self.ns} {p.tiles} {duty}\n".encode())
            p.log.flush()

    def assert_aborted(self):
        saved = json.loads((self.root / "result.json").read_bytes())
        self.assertFalse(saved["finished"])
        self.assertFalse(saved.get("measurement_valid"))
        self.assertEqual(len(self.workers), 2)
        self.assertTrue(all(p.waited and p.log.closed for p in self.workers))

    def test_pipe_rejects_missing_drain_events_before_baseline(self):
        for options in (dict(pipe=True), dict(pipe=1, drain_events=True)):
            with self.subTest(options=options), self.assertRaisesRegex(RuntimeError, "pipe requires"):
                self.simulate(**options)
            self.assertEqual(self.index, -1)
            self.assertFalse(self.root.exists())

    def test_timing_requires_four_workers_and_drains_before_baseline(self):
        for options in (dict(attempt_timing=True, devices=[0, 1, 2, 3]),
                        dict(attempt_timing=True, drain_events=True),
                        dict(attempt_timing=1, drain_events=True, devices=[0, 1, 2, 3])):
            with self.subTest(options=options), self.assertRaisesRegex(RuntimeError, "attempt timing"):
                self.simulate(**options)
            self.assertEqual(self.index, -1)
            self.assertFalse(self.root.exists())

    def test_timed_replay_keeps_slow_acks_without_hits_on_either_transport(self):
        limits = Limits(4, 4, 3, 5, 1.05, 1.05, .97, "server_itl_ms")
        for pipe in (False, True):
            with self.subTest(pipe=pipe):
                report = self.simulate(f"stagger-tp4-timing-{pipe}", devices=[5, 1, 0, 3],
                                       panel_mode="compact", pipe=pipe, first_token_events=True,
                                       drain_events=True, attempt_timing=True)
                self.assertIs(report["attempt_timing"], True)
                result = verify_window(self.root, __file__, limits=limits)
                self.assertTrue(result["timing_ok"])
                self.assertFalse(result["proof_ok"] or result["drain_ok"])
                self.assertEqual(result["drain_ms"]["p99"], 6)
                timing = result["hit_timing"]
                self.assertEqual(timing["all"]["epochs"], 3)
                self.assertGreater(timing["slow"]["unmatched"], 0)
                self.assertEqual(timing["slow"]["window_ns"], 0)

    def test_four_pipes_match_one_epoch_with_separate_pids_and_grants(self):
        devices = [5, 1, 0, 3]
        report = self.simulate("pipe-delayed", pipe=True, drain_events=True, panel_mode="compact",
                               devices=devices)
        self.assertTrue(report["pipe"] and report["finished"] and report["measurement_valid"])
        self.assertEqual(len(self.channels), 4)
        self.assertEqual(len(report["drains"]), 3)
        self.assertTrue(all(not w.active for w in self.channels))
        self.assertTrue(all(p.reader.closed and p.waited for p in self.workers))
        self.assertFalse(list(self.root.glob("*/state")))
        for seq, frame in enumerate(report["frames"], 2):
            self.assertEqual(frame["sequences"], {str(d): seq for d in devices})
        masks = {f["reason"]: f["duty"] for f in report["frames"]}
        self.assertEqual(masks["even"], [1000, 0, 1000, 0])
        self.assertEqual(masks["odd"], [0, 1000, 0, 1000])
        self.assertEqual(masks["hold"], [0] * 4)
        self.assertEqual(masks["return"], [1000] * 4)
        for epoch, group in enumerate(report["drains"], 1):
            self.assertEqual([w["device"] for w in group["workers"]], devices)
            for i, worker in enumerate(group["workers"]):
                self.assertEqual((worker["pid"], worker["epoch"]), (100 + i, epoch))
                self.assertEqual(worker["sequence"], group["sequences"][str(devices[i])])
        self.assertEqual(fleet.read_drains(self.root, report), report["drains"])

    def test_tp4_initial_trim_bounds_first_attempt_without_changing_request_acks(self):
        for pipe in (False, True):
            with self.subTest(pipe=pipe):
                devices = [5, 3, 0, 2]
                report = self.simulate(f"trim-{pipe}", pipe=pipe, drain_events=True, devices=devices)
                expected = report["drains"]
                self.assertEqual(len(expected), 3)
                self.assertEqual(fleet.read_drains(self.root, report), expected)
                # The second fake worker has no startup ACK. Reconstruct it
                # with a publication racing the first warm-up grant.
                key = str(devices[1])
                output = self.root / key / "output"
                raw = output.read_text()
                first = report["frames"][0]
                seq = first["sequences"][key]
                resume = next(line for line in raw.splitlines() if line.startswith("NRESUME1 "))
                self.assertEqual(int(resume.split()[1]), seq)
                admitted = int(resume.split()[3])
                self.assertGreater(admitted, first["end_ns"])
                trim = f'NDRAIN1 {seq - 1} {first["start_ns"] - 1} 0 0 0 '
                output.write_text(trim + f"{admitted}\n" + raw)
                self.assertEqual(fleet.read_drains(self.root, report), expected)
                output.write_text(trim + f"{admitted + 1}\n" + raw)
                with self.assertRaises(ValueError):
                    fleet.read_drains(self.root, report)

    def test_pipe_loss_during_measurement_is_not_normal_shutdown(self):
        report = self.simulate("pipe-one", pipe=True, drain_events=True, devices=[3])
        output = self.root / "3" / "output"
        initial = output.read_bytes()
        stop = report["pipe_shutdown_ns"]
        output.write_bytes(initial + f"NPIPE1 CLOSED {stop}\n".encode())
        self.assertEqual(fleet.read_drains(self.root, report), report["drains"])
        for bad in (f"NPIPE1 CLOSED {stop-1}\n", "NPIPE1 BROKEN\n",
                    f"NPIPE1 CLOSED {stop}\nNPIPE1 CLOSED {stop+1}\n"):
            output.write_bytes(initial + bad.encode())
            with self.assertRaises(ValueError):
                fleet.read_drains(self.root, report)

    def tp4_idle(self, fault):
        return self.simulate("stagger-tp4-" + fault, devices=[5, 1, 0, 3], panel_mode="compact",
                             pipe=True, drain_events=True, first_token_events=True, decode=False)

    def test_tp4_idle_replays_last_card_ack_and_same_pid_resume(self):
        report = self.tp4_idle("late")
        self.assertNotIn("attempt_timing", report)
        self.assertTrue(report["measurement_valid"])
        self.assertEqual(len(report["drains"]), 3)
        pair = report["calls"][6]["batch"]
        self.assertEqual([r["first_ns"] - r["request_in_ns"] for r in pair],
                         [60_000_000, 600_000_000])
        self.assertTrue(all(r["overlap"]["active_devices"] == 0 for r in pair))
        pids = {5: 100, 1: 101, 0: 102, 3: 103}
        for event in report["drains"]:
            self.assertEqual({w["device"]: w["pid"] for w in event["workers"]}, pids)
            for worker in event["workers"]:
                self.assertGreaterEqual(worker["resume_grant_ns"], event["request_end_ns"])
                self.assertEqual(worker["resume_first_done_ns"], worker["idle_first_done_ns"])
        # No proofs or server token times in this fixture. Replay can still
        # measure the slowest ACK independently of the overall verdict.
        limits = Limits(4, 4, 3, 5, 1.05, 1.05, .97, "server_itl_ms")
        result = verify_window(self.root, __file__, limits=limits)
        self.assertNotIn("timing_ok", result)
        self.assertNotIn("hit_timing", result)
        self.assertEqual(result["drain_ms"]["n"], 3)
        self.assertEqual(result["drain_ms"]["p99"], 6)
        self.assertFalse(result["drain_ok"] or result["qualified"] or result["proof_ok"])
        self.assertEqual(result["controlled"]["server_itl_ms"]["n"], 0)

    def test_tp4_final_request_requires_unbroken_worker_history(self):
        for fault in ("missing", "rewind"):
            with self.subTest(fault=fault):
                report = self.tp4_idle(fault)
                self.assertTrue(report["finished"])
                self.assertFalse(report["measurement_valid"])
                self.assertIn("drain_error", report)
                self.assertFalse(verify_window(self.root, __file__)["drain_ok"])

    def test_tp4_pipe_break_on_last_device_prevents_pair_dispatch(self):
        with self.assertRaisesRegex(RuntimeError, "failed to inhibit workers"):
            self.tp4_idle("eof")
        saved = json.loads((self.root / "result.json").read_bytes())
        self.assertEqual(saved["pipe_error"]["device"], 3)
        self.assertEqual(self.index, 5)
        self.assertEqual([call["index"] for call in saved["calls"]], list(range(6)))
        self.assertFalse(saved["finished"] or saved.get("measurement_valid"))
        self.assertEqual(len(self.workers), 4)
        self.assertTrue(all(p.waited and p.reader.closed for p in self.workers))
        self.assertTrue(all(not w.active for w in self.channels))

    def test_pipe_single_card_and_staggered_decode(self):
        single = self.simulate("pipe-one", pipe=True, drain_events=True, devices=[3])
        self.assertTrue(single["measurement_valid"])
        self.assertEqual(single["drains"][0]["workers"][0]["device"], 3)
        report = self.simulate("stagger", pipe=True, drain_events=True, decode=True, first_token_events=True)
        self.assertTrue(report["measurement_valid"])
        controlled = report["calls"][6]
        self.assertTrue(controlled["arrival"]["ok"])
        self.assertEqual(controlled["batch"][1]["overlap"]["active_devices"], 2)
        for worker in report["drains"][-1]["workers"]:
            self.assertGreaterEqual(worker["resume_grant_ns"], controlled["batch"][1]["first_ns"])
            self.assertGreater(worker["idle_first_done_ns"], controlled["batch"][0]["done_ns"])

    def test_pipe_rejects_incomplete_ack_on_one_device(self):
        for fault in ("missing-ack", "wrong-seq", "busy-held", "busy-gap", "missing-resume"):
            with self.subTest(fault=fault):
                report = self.simulate(fault, pipe=True, drain_events=True)
                self.assertTrue(report["finished"] and report["drain_error"])
                self.assertFalse(report["measurement_valid"])
                self.assertTrue(all(not d["workers"] for d in report["drains"]))

    def test_broken_pipe_aborts_group_before_another_batch(self):
        for fault, last in (("pipe-break-revoke", 3), ("pipe-break-grant", 3), ("pipe-break-stream", 4)):
            with self.subTest(fault=fault):
                with self.assertRaises((BrokenPipeError, RuntimeError)):
                    self.simulate(fault, pipe=True, drain_events=True)
                self.assert_aborted()
                self.assertEqual(self.index, last)
                saved = json.loads((self.root / "result.json").read_bytes())
                self.assertEqual(saved["pipe_error"]["device"], 1)
                self.assertTrue(all(not w.active for w in self.channels))
                if last == 4:
                    self.assertIn(("http-exit", 4, True), self.events)

    def test_pipe_aborts_on_lease_loss_and_reaps_hung_workers(self):
        for fault, message in (("lost-lease", "lease lost"), ("hung", "worker counters")):
            with self.subTest(fault=fault):
                with self.assertRaisesRegex(RuntimeError, message):
                    self.simulate(fault, pipe=True, drain_events=True)
                self.assert_aborted()
                self.assertTrue(all(not w.active for w in self.channels))
                self.assertEqual(self.workers[0].killed, fault == "hung")

    def test_pipe_startup_failures_never_broadcast_grants(self):
        for fault, message in (("pipe-timeout", "startup timeout"), ("pipe-early", "unexpected work"),
                               ("pipe-handoff", "handoff failed")):
            with self.subTest(fault=fault):
                with self.assertRaisesRegex((OSError, RuntimeError), message):
                    self.simulate(fault, pipe=True, drain_events=True)
                self.assert_aborted()
                self.assertEqual(self.index, 3)
                self.assertTrue(all(w.sequence == 1 and not w.active for w in self.channels))

    def test_explicit_worker_shape_and_complete_counters(self):
        for mode, rows, cols, tiles in (("square", 1024, 1024, 8192),
                                       ("wide", 1024, 8192, 65536),
                                       ("compact", 1536, 5120, 61440)):
            with self.subTest(mode=mode):
                report = self.simulate(mode, panel_mode=mode)
                self.assertEqual(self.panel, (rows, cols, mode))
                self.assertEqual((report["rows"], report["cols"], report["panel_mode"]), self.panel)
                self.assertEqual((report["K"], report["tile_rows"], report["tile_cols"]), (4096, 8, 16))
                for worker in report["workers"].values():
                    self.assertEqual(worker["counters"][2], worker["counters"][1] * tiles)
                observed = report["phases"][1]["summary"]["per_device"]["0"]
                self.assertEqual(observed["th_s"],
                                 observed["delta_tiles"] * 524288 / (observed["elapsed_ns"] * 1000))

    def test_bad_geometry_fails_before_baseline(self):
        for panel in (dict(panel_mode="compact", rows=1024), dict(rows=1536, cols=4096),
                      dict(panel_mode="wide", cols=5120), dict(cols=1024.0), dict(rows=True)):
            with self.subTest(panel=panel), self.assertRaises(ValueError):
                self.simulate(**panel)
            self.assertFalse(self.root.exists())
            self.assertEqual(self.index, -1)

    def test_dispatch_timestamps_bound_the_group_callback(self):
        ms = 1_000_000
        original = self.request

        @contextmanager
        def executor(max_workers):
            self.assertEqual(max_workers, 1)
            self.ns += ms  # Executor setup precedes dispatch.

            def submit(fn, *args):
                self.ns += 2 * ms
                return fn(*args)

            yield SimpleNamespace(submit=submit)

        def request(index, *args):
            self.assertEqual(len(args), int(with_events))
            self.ns += 3 * ms  # Client preparation precedes start_ns.
            return original(index, *args)

        for with_events in (False, True):
            with self.subTest(events=with_events), patch.object(fleet, "ThreadPoolExecutor", executor), \
                    patch.object(self, "request", request):
                self.simulate(f"dispatch-{with_events}", first_token_events=with_events)
                report = json.loads((self.root / "result.json").read_bytes())
                self.assertEqual([call["index"] for call in report["calls"]], list(range(8)))
                for call in report["calls"]:
                    self.assertEqual(call["callback_ns"] - call["dispatch_ns"], 2 * ms)
                    self.assertEqual(len(call["batch"]), 2 if call["index"] in (3, 6) else 1)
                    for row in call["batch"]:
                        self.assertEqual(call["dispatch_ns"] - row["request_in_ns"], ms)
                        self.assertEqual(row["start_ns"] - call["callback_ns"], 3 * ms)
                        self.assertNotIn("entry_ttft_ms", row)
                        # The mock runs all stages on our one simulated clock.
                        self.assertEqual(row["first_ns"] - row["request_in_ns"],
                                         (row["ttft_ms"] + 6) * ms)
                    if call["controlled"]:
                        hold = report["drains"][call["index"] - 4]
                        self.assertLessEqual(hold["inhibit_published_ns"], call["dispatch_ns"])

    def test_end_phases_are_final_only_and_cover_the_last_done_to_gate_end(self):
        ms = 1_000_000
        make_request, metrics, write = self.request, self.metrics, Path.write_text
        snapshots = []
        polls = 0

        def request(index):
            # Return a completed batch, as the real executor callback does.
            rows = make_request(index).result()
            if index == 6:
                rows[0]["last_ns"] = rows[0]["done_ns"] = self.end - 5 * ms
            self.ns = self.end + ms
            return rows

        @contextmanager
        def executor(max_workers):
            def submit(fn):
                rows = fn()
                self.ns += 2 * ms
                return SimpleNamespace(done=lambda: True, result=lambda: rows)

            yield SimpleNamespace(submit=submit)
            self.ns += 3 * ms

        def record(path, text, **kwargs):
            if path.name == "result.json":
                snapshots.append(json.loads(text))
                self.ns += 4 * ms
            return write(path, text, **kwargs)

        def sample(url, timeout):
            nonlocal polls
            text = metrics(url, timeout)
            if self.index == 6 and polls < 28:
                polls += 1
                # Break every quiet pair through poll 24 and stay busy on 25.
                if (polls % 3 == 0 and polls <= 24) or polls == 25:
                    return text.replace("requests_running 0", "requests_running 1")
            return text

        with patch.object(fleet, "ThreadPoolExecutor", executor), patch.object(self, "request", request), \
                patch.object(Path, "write_text", record), patch.object(fleet, "read_metrics", sample):
            data = self.simulate()
        self.assertEqual([len(s["calls"]) for s in snapshots], [1, 2, 3, 4, 5, 6, 7, 8, 8])
        self.assertTrue(all("end_phases" not in c for s in snapshots[:-1] for c in s["calls"]))
        self.assertEqual(snapshots[-1]["calls"], data["calls"])
        self.assertEqual([c["index"] for c in data["calls"] if "end_phases" in c], [4, 5, 6])
        for call, event, count in zip(data["calls"][4:7], data["drains"], (3, 3, 28)):
            done = max(row["done_ns"] for row in call["batch"])
            end = done + (10 + 60 * (count - 1)) * ms
            self.assertEqual(call["end_phases"], dict(
                request_return_ns=done + ms, future_seen_ns=done + 3 * ms,
                save_begin_ns=done + 6 * ms, save_end_ns=done + 10 * ms,
                drain_begin_ns=done + 10 * ms, drain_end_ns=end, drain_polls=count))
            self.assertEqual(event["request_end_ns"], end)

    def test_end_phases_are_absent_on_incomplete_windows(self):
        for fault, error in (("partial-batch", "stream failed"), ("no-drain", "no idle confirmation"),
                             ("ids-missing", "request ID binding")):
            with self.subTest(fault=fault):
                with self.assertRaisesRegex(RuntimeError, error):
                    self.simulate(fault)
                self.assert_aborted()
                data = json.loads((self.root / "result.json").read_bytes())
                self.assertTrue(all("end_phases" not in c for c in data["calls"]))

    def test_failed_summary_does_not_publish_end_phases(self):
        with patch.object(fleet, "summarize_arrival", return_value={}):
            with self.assertRaises(KeyError):
                self.simulate()
        self.assert_aborted()
        data = json.loads((self.root / "result.json").read_bytes())
        self.assertEqual(len(data["calls"]), 8)
        self.assertTrue(all("end_phases" not in c for c in data["calls"]))

    def test_controlled_stop_and_resumption(self):
        report = self.simulate()
        self.assertTrue(report["finished"] and report["measurement_valid"])
        self.assertFalse(report["drain_events"])
        self.assertEqual(report["frames"], [])
        phases = {p["name"]: p["summary"]["active_devices"] for p in report["phases"]}
        self.assertEqual(phases, {"warmup": 2, "all": 2, "even": 1, "odd": 1, "hold": 0,
                                  "return": 2, "final": 2})
        self.assertTrue(all(p.waited and not p.killed and not p.terminated for p in self.workers))
        self.assertIn(("http-exit", 7, True), self.events)

    def test_worker_ack_and_first_idle_completion_match_each_request(self):
        report = self.simulate(drain_events=True)
        self.assertTrue(report["finished"] and report["measurement_valid"])
        self.assertIsNone(report.get("drain_error"))
        self.assertTrue(all(set(f["sequences"]) == {"0", "1"} for f in report["frames"]))
        frames = [f for f in report["frames"] if f["reason"] == "request"]
        self.assertEqual(len(frames), 3)
        self.assertEqual([d["epoch"] for d in report["drains"]], [1, 2, 3])
        for frame, drain in zip(frames, report["drains"]):
            self.assertEqual(frame["duty"], [0, 0])
            self.assertEqual(frame["sequences"], drain["sequences"])
            self.assertEqual([w["device"] for w in drain["workers"]], [0, 1])
            for worker in drain["workers"]:
                device = worker["device"]
                self.assertEqual(worker["pid"], self.workers[device].pid)
                self.assertEqual(worker["epoch"], drain["epoch"])
                self.assertEqual(worker["sequence"], frame["sequences"][str(device)])
                self.assertLess(worker["last_done_ns"], worker["hold_seen_ns"])
                self.assertEqual(worker["drained_ack_ns"], frame["start_ns"] + 2_000_000)
                self.assertGreaterEqual(worker["resume_grant_ns"], drain["request_end_ns"])
                self.assertEqual(worker["resume_first_done_ns"], worker["resume_grant_ns"] + 3_000_000)
                self.assertEqual(worker["idle_first_done_ns"], worker["resume_first_done_ns"])
        saved = json.loads((self.root / "result.json").read_bytes())
        self.assertEqual(fleet.read_drains(self.root, saved), report["drains"])

    def test_unreliable_drain_evidence_cannot_use_progress_as_ack(self):
        for fault in ("missing-ack", "wrong-seq", "busy-held", "busy-gap", "missing-resume"):
            with self.subTest(fault=fault):
                report = self.simulate(fault, drain_events=True)
                self.assertTrue(report["finished"] and report["measurement_valid"])
                self.assertTrue(report["drain_error"])
                self.assertTrue(all(not d["workers"] for d in report["drains"]))
                self.assertTrue(all(p.waited and p.log.closed for p in self.workers))

    def test_unreported_activity_during_second_pause_after_decode(self):
        report = self.simulate("stagger-busy-after-decode", first_token_events=True,
                               decode=True, drain_events=True)
        self.assertTrue(report["measurement_valid"])
        self.assertIn("drain_error", report)

    def test_saved_four_card_report_matches_phase_energy_windows(self):
        devices = [5, 1, 0, 3]
        cards = {d: f"GPU-00000000-0000-0000-0000-{d:012x}" for d in devices}
        for mode in ("healthy", "ids-good"):
            self.simulate(mode, devices=devices, drain_events=True, first_token_events=True, pipe=True)
            report = json.loads((self.root / "result.json").read_text())
            start = report["calls"][1]["batch"][0]["request_in_ns"]
            end = max(row["done_ns"] for row in report["calls"][6]["batch"])
            gap = 50_000_000
            samples = [dict(device=d, uuid=u, time_ns=t, power_mw=10_000, temp_c=55,
                            used_bytes=100, total_bytes=4096)
                       for t in range(start, end + gap, gap) for d, u in cards.items()]
            result = summarize_phase_energy(report, samples, cards, max_gap_ns=gap)
            for name in ("baseline", "controlled"):
                phase = result[name]
                # Three 1.2 s windows on four 10 W boards. The paired group
                # contributes twice the tokens while using the same wall time.
                self.assertEqual(phase["duration_ns"], 3_600_000_000)
                self.assertEqual(phase["tokens"], 16)
                self.assertAlmostEqual(phase["energy_j"], 144)
                self.assertAlmostEqual(phase["j_per_token"], 9)

    def test_request_ids_cover_all_streams_including_post_check(self):
        report = self.simulate("ids-good")
        self.assertTrue(report["finished"])
        self.assertEqual(len({r["request_id"] for c in report["calls"] for r in c["batch"]}), 10)
        for fault in ("ids-missing", "ids-repeat"):
            with self.subTest(fault=fault), self.assertRaisesRegex(RuntimeError, "request ID binding"):
                self.simulate(fault)
            self.assertTrue(all(w.waited for w in self.workers))
            self.assertFalse(json.loads((self.root / "result.json").read_text()).get("finished"))

    def test_staggered_streams_hold_until_both_first_chunks(self):
        report = self.simulate("stagger", first_token_events=True, decode=True, drain_events=True)
        self.assertTrue(report["measurement_valid"])
        self.assertIsNone(report.get("drain_error"))
        controlled = report["calls"][6]
        self.assertTrue(controlled["arrival"]["ok"])
        self.assertEqual(controlled["arrival"]["nonzero_or_invalid_grants"], 0)
        self.assertEqual(controlled["batch"][1]["overlap"]["active_devices"], 2)
        drain = report["drains"][-1]
        self.assertEqual(len(drain["workers"]), 2)
        for worker in drain["workers"]:
            self.assertGreaterEqual(worker["resume_grant_ns"], controlled["batch"][1]["first_ns"])
            self.assertLess(worker["resume_first_done_ns"], controlled["batch"][0]["done_ns"])
            self.assertGreater(worker["idle_first_done_ns"], drain["request_end_ns"])

    def test_missing_first_chunk_feedback_holds_entire_request(self):
        report = self.simulate("stagger-legacy")
        self.assertTrue(report["measurement_valid"])
        control = report["calls"][6]
        self.assertTrue(control["arrival"]["ok"])
        self.assertEqual(control["arrival"]["nonzero_or_invalid_grants"], 0)
        self.assertEqual(control["batch"][1]["overlap"]["active_devices"], 0)
        self.assertEqual(control["batch"][0]["epoch"], report["drains"][-1]["epoch"])
        self.assertTrue(all(call["batch"][0]["request_in_ns"] <= call["batch"][0]["start_ns"]
                            for call in report["calls"]))

    def test_decode_without_events_refused_before_any_load(self):
        with self.assertRaisesRegex(RuntimeError, "decode requires"):
            self.simulate(decode=True)
        self.assertEqual(self.index, -1)

    def test_missing_first_event_fails_closed(self):
        with self.assertRaisesRegex(RuntimeError, "missing first token event"):
            self.simulate("missing-event", first_token_events=True)
        self.assert_aborted()

    def test_arrival_requires_explicit_hold_and_worker_samples(self):
        batch = [dict(ok=True, start_ns=100, first_ns=500)]
        samples = [(t, 0, 0, 0) for t in (110, 200, 300, 490)]
        trace = [[99, "request", [0], None]]
        self.assertTrue(fleet.summarize_arrival(batch, trace, samples, [0])["ok"])
        for events, rows in (([], samples), (trace, samples[:1]),
                             (trace, samples[:-1] + [(490, 0, 1, 0)]),
                             (trace, samples[:-1] + [(490, 0, 0, -1)]),
                             (trace + [[100, "drain", [0], None]], samples),
                             (trace + [[280, "request", [0], None]], samples),
                             (trace + [[98, "arrival", [0], None]], samples),
                             (trace + [[280, "arrival", [False], None]], samples),
                             (trace + [[280, "decode", [1], None]], samples)):
            self.assertFalse(fleet.summarize_arrival(batch, events, rows, [0])["ok"])

    def test_unexpected_demand_and_missing_metrics_stop_before_http_drain(self):
        for fault, error in (("foreign", "scheduler"), ("lost-lease", "lease"), ("missing", "incomplete")):
            with self.subTest(fault=fault):
                with self.assertRaisesRegex((ValueError, RuntimeError), error):
                    self.simulate(fault)
                self.assert_aborted()
                self.assertEqual(self.events[-3:], [("abort", 0), ("abort", 0), ("http-exit", 4, True)])

    def test_phase_and_drain_require_real_idle(self):
        for fault, reason in (("foreign-prefill", "foreign work"), ("pressure", "memory pressure"),
                              ("no-drain", "no idle confirmation")):
            with self.subTest(fault=fault):
                with self.assertRaisesRegex(RuntimeError, reason):
                    self.simulate(fault)
                self.assert_aborted()

    def test_incomplete_pair_cannot_count_as_success(self):
        with self.assertRaisesRegex(RuntimeError, "stream failed"):
            self.simulate("partial-batch")
        self.assert_aborted()

    def test_finished_is_not_valid_without_hold_or_telemetry(self):
        for fault in ("bad-hold", "sample-loss", "lost-duty"):
            with self.subTest(fault=fault):
                report = self.simulate(fault)
                self.assertFalse(report["measurement_valid"])
                self.assertTrue(all(p.waited for p in self.workers))

    def test_keyboard_interrupt_during_first_wait_reaps_every_worker(self):
        devices = [5, 1, 0, 3]
        with self.assertRaises(KeyboardInterrupt) as caught:
            self.simulate("interrupt-wait", pipe=True, drain_events=True,
                          panel_mode="compact", devices=devices)
        self.assertEqual(len(self.workers), 4)
        self.assertIs(caught.exception, self.workers[0].interrupt)
        self.assertEqual(self.workers[0].waits, [3, 1])
        self.assertEqual(self.workers[0].kills, 0)
        self.assertTrue(all(p.waited and p.reader.closed for p in self.workers))
        self.assertTrue(all(not w.active for w in self.channels))
        saved = json.loads((self.root / "result.json").read_bytes())
        self.assertFalse(saved["finished"])
        self.assertFalse(saved.get("measurement_valid"))
        self.assertEqual([saved["workers"][str(d)]["exit"] for d in devices], [0] * 4)

    def test_interrupted_final_wait_does_not_repeat_kill_or_restart_timeout(self):
        with self.assertRaises(KeyboardInterrupt) as caught:
            self.simulate("interrupt-after-kill", pipe=True, drain_events=True,
                          devices=[5, 1, 0, 3])
        first = self.workers[0]
        self.assertIs(caught.exception, first.interrupt)
        self.assertEqual(first.kills, 1)
        self.assertEqual(first.waits, [3, 3, 1])
        self.assertTrue(all(p.waited for p in self.workers[1:]))
        self.assertIn("unreaped devices", " ".join(caught.exception.__notes__))
        saved = json.loads((self.root / "result.json").read_bytes())
        self.assertFalse(saved["finished"])
        self.assertIsNone(saved["workers"]["5"]["exit"])

    def test_partial_start_collects_every_launched_worker(self):
        devices = [5, 1, 0, 3]
        with self.assertRaisesRegex(OSError, "spawn failed"):
            self.simulate("partial-start", pipe=True, drain_events=True,
                          panel_mode="compact", devices=devices)
        self.assertEqual(len(self.workers), 1)
        self.assertTrue(self.workers[0].waited and self.workers[0].reader.closed)
        self.assertTrue(all(not w.active for w in self.channels))
        self.assertFalse(json.loads((self.root / "result.json").read_bytes())["finished"])

    def test_partial_start_preserves_spawn_failure_if_reaping_also_fails(self):
        with self.assertRaises(OSError) as caught:
            self.simulate("partial-reap-failure", pipe=True, drain_events=True,
                          devices=[5, 1, 0, 3])
        self.assertIs(caught.exception, self.spawn_error)
        self.assertIn("unreaped devices", " ".join(caught.exception.__notes__))
        self.assertEqual([p.kills for p in self.workers], [1])
        self.assertTrue(all(not w.active for w in self.channels))
        saved = json.loads((self.root / "result.json").read_bytes())
        self.assertFalse(saved["finished"])
        self.assertEqual(set(saved["workers"]), {"5"})

    def test_partial_start_preserves_spawn_failure_on_stop_interrupt(self):
        with patch.object(Path, "touch", side_effect=KeyboardInterrupt):
            with self.assertRaises(OSError) as caught:
                self.simulate("partial-start", pipe=True, drain_events=True)
        self.assertIs(caught.exception, self.spawn_error)
        self.assertIn("KeyboardInterrupt", " ".join(caught.exception.__notes__))
        self.assertTrue(self.workers[0].terminated and self.workers[0].waited)
        self.assertTrue(all(not w.active for w in self.channels))

    def test_pipe_close_failure_does_not_replace_lease_loss(self):
        close = InferencePipe._shutdown

        def fail_after_close(writer):
            close(writer)
            if writer is self.channels[0]:
                raise OSError("pipe close failed")

        with patch.object(InferencePipe, "_shutdown", fail_after_close):
            with self.assertRaisesRegex(RuntimeError, "lease lost") as caught:
                self.simulate("lost-lease", pipe=True, drain_events=True)
        self.assertIn("failed to close all pipes", caught.exception.__notes__)
        self.assert_aborted()
        self.assertTrue(json.loads((self.root / "result.json").read_bytes())["pipe_close_error"])

    def test_one_reap_failure_still_collects_remaining_workers(self):
        with self.assertRaisesRegex(RuntimeError, "unable to reap"):
            self.simulate("reap-failure")
        self.assertEqual(len(self.workers), 2)
        self.assertTrue(self.workers[0].killed)
        self.assertFalse(self.workers[0].waited)
        self.assertTrue(self.workers[1].waited)

    def test_kill_error_still_waits_for_exit_and_fails_the_window(self):
        with self.assertRaisesRegex(RuntimeError, "failed to kill worker"):
            self.simulate("kill-error", pipe=True, drain_events=True)
        self.assert_aborted()
        self.assertEqual([p.kills for p in self.workers], [1, 0])
        self.assertEqual(self.workers[0].waits, [3, 3])
        self.assertTrue(all(p.reader.closed for p in self.workers))

    def test_interrupt_and_reap_failure_raise_the_original_interrupt(self):
        with self.assertRaises(KeyboardInterrupt) as caught:
            self.simulate("interrupt-reap-failure", pipe=True, drain_events=True)
        self.assertIs(caught.exception, self.workers[0].interrupt)
        self.assertTrue(self.workers[1].waited and self.workers[1].reader.closed)
        self.assertTrue(all(not w.active for w in self.channels))
        self.assertIn("unreaped devices", "; ".join(caught.exception.__notes__))

    def test_shutdown_fallbacks_reap_all_owned_workers(self):
        with self.assertRaisesRegex(RuntimeError, "worker counters"):
            self.simulate("hung")
        self.assert_aborted()
        self.assertEqual([p.killed for p in self.workers], [True, False])
        with patch.object(Path, "touch", side_effect=OSError), self.assertRaisesRegex(RuntimeError, "worker counters"):
            self.simulate("no-stop-file")
        self.assert_aborted()
        self.assertTrue(all(p.terminated for p in self.workers))


if __name__ == "__main__":
    unittest.main()
