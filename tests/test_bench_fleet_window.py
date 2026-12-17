"""In-memory time, scheduler, peers and child processes. Only scratch logs touch disk."""
from contextlib import contextmanager, nullcontext
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import bench_fleet_window as fleet


class WindowTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        replacements = dict(
            os=SimpleNamespace(geteuid=lambda: 1000, environ={}), sys=SimpleNamespace(platform="linux"),
            time=SimpleNamespace(monotonic=lambda: self.ns / 1e9, perf_counter_ns=lambda: self.ns,
                                 sleep=self.tick),
            Peer=self.peer, Writer=self.writer, read_metrics=self.metrics, ThreadPoolExecutor=self.executor,
            subprocess=SimpleNamespace(Popen=self.spawn, TimeoutExpired=subprocess.TimeoutExpired,
                                       STDOUT=-2, DEVNULL=-3))
        self.enterContext(patch.multiple(fleet, **replacements))
        self.enterContext(patch("socket.socket", side_effect=AssertionError("unexpected network")))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("unexpected subprocess")))

    def simulate(self, fault="healthy"):
        self.fault = fault
        self.root = self.base / fault
        self.ns, self.end, self.index = 0, 0, -1
        self.workers, self.events = [], []
        return fleet.run_window(self.root, __file__, [0, 1], self.request, self.guard, "fixture")

    @contextmanager
    def executor(self, max_workers):
        self.assertEqual(max_workers, 1)
        try:
            yield SimpleNamespace(submit=lambda request, i: request(i))
        finally:
            self.events.append(("http-exit", self.index, (self.root / "stop").exists()))

    def request(self, i):
        self.index = i
        self.end = self.ns + 480_000_000
        batch = [dict(ok=True, itl_est_ms=10, ttft_ms=60, first_ns=self.ns + 60_000_000,
                      last_ns=self.end) for _ in range(2 if i in (3, 6) else 1)]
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
        prompt = int(self.fault == "foreign-prefill" and len(self.workers) == 2)
        kv = .85 if self.fault == "pressure" and len(self.workers) == 2 else 0
        return (f"vllm:num_requests_running {running}\nvllm:num_requests_waiting 0\n"
                f"vllm:prompt_tokens_total {prompt}\nvllm:generation_tokens_total 0\n"
                f"vllm:kv_cache_usage_perc {kv}\n")

    def peer(self, work, device, cols):
        work.mkdir()
        return nullcontext(SimpleNamespace(profile=work / "profile.json", receipts=[], error=None))

    def writer(self, path):
        def send(action):
            self.workers[int(path.parent.name)].action = action
            if action.reason == "abort":
                self.events.append(("abort", action.permille))

        @contextmanager
        def owned():
            try:
                yield writer
            finally:
                writer.send = lambda _: self.fail("control write after release")

        writer = SimpleNamespace(path=path, send=send)
        writer.owned = owned
        return writer

    def spawn(self, cmd, *, cwd, stdout, **kwargs):
        self.assertEqual(cmd[cmd.index("--stop-file") + 1], self.root / "stop")
        p = SimpleNamespace(pid=100 + len(self.workers), returncode=None, tiles=0, log=stdout,
                            killed=False, terminated=False, waited=False, action=None)
        self.workers.append(p)

        def wait(timeout):
            self.assertEqual(timeout, 3)
            self.assertTrue((self.root / "stop").exists() or p.terminated)
            if self.fault == "hung" and p.pid == 100 and not p.killed:
                raise subprocess.TimeoutExpired("fake", timeout)
            p.waited = True
            p.returncode = -9 if p.killed else -15 if p.terminated else 0
            stdout.write(f"1 {p.tiles // 8192} {p.tiles} 0 0 0 0 0 0\n".encode())
            return p.returncode

        p.wait = wait
        p.poll = lambda: p.returncode
        p.kill = lambda: setattr(p, "killed", True)
        p.terminate = lambda: setattr(p, "terminated", True)
        return p

    def tick(self, dt):
        self.ns += round(dt * 1e9)
        for p in self.workers:
            if p.waited:
                continue
            duty = p.action.permille
            if duty or (self.fault == "bad-hold" and p.action.reason == "hold"):
                p.tiles += 8192
            if self.index == 4 and self.ns < self.end:
                if self.fault == "sample-loss":
                    continue
                if self.fault == "lost-duty":
                    duty = -1
            p.log.write(f"NPROG1 {self.ns} {p.tiles} {duty}\n".encode())

    def assert_aborted(self):
        saved = json.loads((self.root / "result.json").read_bytes())
        self.assertFalse(saved["finished"])
        self.assertFalse(saved.get("measurement_valid"))
        self.assertEqual(len(self.workers), 2)
        self.assertTrue(all(p.waited and p.log.closed for p in self.workers))

    def test_controlled_stop_and_resumption(self):
        report = self.simulate()
        self.assertTrue(report["finished"] and report["measurement_valid"])
        phases = {p["name"]: p["summary"]["active_devices"] for p in report["phases"]}
        self.assertEqual(phases, {"warmup": 2, "all": 2, "even": 1, "odd": 1, "hold": 0,
                                  "return": 2, "final": 2})
        self.assertTrue(all(p.waited and not p.killed and not p.terminated for p in self.workers))
        self.assertIn(("http-exit", 7, True), self.events)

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
