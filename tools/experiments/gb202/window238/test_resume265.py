# SPDX-License-Identifier: MIT
"""Replay the actual resume path without starting a GPU, a worker or a gateway."""
import ast
from hashlib import sha256
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import resume265
from tools.experiments.gb202.window238.resume_cost import resume_cost
from test_assemble252 import templates, sizes
from test_board261 import instantiate, ranks
from test_site252 import ROOTS, SCALE


class Cost(unittest.TestCase):
    def test_overlap_and_bad_input(self):
        main = dict(begin=0, fresh_begin=1, fresh_end=11, ready=13, check1=15,
                    extend=22, check2=24, send=24, end=25)
        for start, stop, both, outside, lead in (
                (3, 5, 2, 4, -3), (2, 8, 6, 4, 0), (1, 10, 6, 1, 2),
                (8, 11, 0, 1, 3), (10, 10, 0, 4, 2)):
            row = dict(main, engine_start=2, engine_end=8, isolation_start=start, isolation_end=stop)
            self.assertEqual(resume_cost(dict(row)),
                             dict(stages=(1, 10, 2, 2, 7, 2, 0, 1), total=25, both=both,
                                  outside=outside, lead=lead))
        for change in (dict(end=True), dict(engine_start=0), dict(check1=14.0),
                       dict(extend=25), dict(begin=-1), dict(isolation_end=12),
                       dict(end=1 << 63), dict(engine_end=1)):
            with self.assertRaises(ValueError):
                resume_cost(dict(row, **change))
        with self.assertRaises(ValueError):
            resume_cost(main)


@unittest.skipUnless(SCALE and all(ROOTS.values()), "provide pinned W32 templates")
class Resume(unittest.TestCase):
    def test_packed_pair(self):
        for leg, cfg, files, local in templates(check_builder=True, resume=True):
            self.assertLessEqual(max(sizes(cfg, files)), 60000)
            job = files["release/job.py"].decode()
            instantiate(files, cfg["stock"], ranks(job), diagnostics=True)
            self.assertIn("revoke_mono_ns", job)
            if leg == "B":
                self.assertIn("abort_mono_ns", job)
                self.assertIn("assert bt()-begin<180_000_000", job)
                self.assertIn(sha256(files["release/worker25.py"]).hexdigest(),
                              local["session81.py"].decode())

    def replay(self, *, age=199, final_fail=False, demand=False, warmup=False):
        source = (Path(ROOTS["ARCHIVE"]) / "b48/release/worker25.py").read_text()
        with self.assertRaises(ValueError):
            resume265.worker(source + "# changed")
        tree = ast.parse(resume265.worker(source))
        worker, = [c for c in tree.body if isinstance(c, ast.ClassDef) and c.name == "Worker"]
        names = {"_drive", "_idle", "_ready", "_send_frame", "_publish"}
        worker.body = [f for f in worker.body if isinstance(f, ast.FunctionDef) and f.name in names]
        need, = [f for f in tree.body if isinstance(f, ast.FunctionDef) and f.name == "need"]
        events = []
        now = 0

        def extend(root, report, begin, checkpoint, audit):
            self.assertNotIn("resume265", report)
            self.assertEqual(checkpoint, "original")
            events.append("extend")
            if demand:
                w.gate._revision += 1

        def tick():
            return now

        def check():
            if final_fail and events[-1:] == ["extend"]:
                raise RuntimeError("retired")
            events.append("check")

        def publish(ranks, pipes, decision, epoch, begin, deadline, clock, close):
            self.assertLess(clock(), deadline)
            events.append("publish")
            return dict(duty=[1000]*4, start_ns=clock())

        def observe(read, **kwargs):
            nonlocal now
            sample = read()
            now = age * 10**6
            action = NS(permille=1000)
            w._publish(action, 1, sample)
            return action

        env = dict(clock=tick, MS=10**6, TTL=350*10**6, extend=extend,
                   SimpleNamespace=NS, RANKS=tuple(range(4)))
        exec(compile(ast.Module([need, worker], []), "<cpu-only>", "exec"), env)
        w = env["Worker"]()
        w.frames = [dict(duty=[0]*4, start_ns=0)]
        w.state = "warmup" if warmup else "resume"
        w.monitor = NS(worker_ready=lambda:True)
        w.writer, w.pipes = NS(close=None), None
        w.ranks, w.root, w.report, w.checkpoint = {}, None, {}, "original"
        w.lib = NS(fanout=NS(publish=publish), bench_resident_loopback=NS(
            _audit=lambda *args, **kwargs: events.append("audit")))
        w._check, w.fresh = check, lambda:True
        w.gate = NS(failed=False, _revision=2, observe=observe)
        w.resume_version, w.until = (1, 2), 10**9
        self.events, self.report = events, w.report
        w._drive()

    def test_ready_and_final_check_surround_extension(self):
        self.replay()
        self.assertEqual(self.events, ["check", "check", "extend", "check", "publish"])
        self.assertIn("end", self.report["resume265"])
        self.replay(warmup=True)
        self.assertEqual(self.events, ["check", "check", "audit", "check", "publish"])
        self.assertNotIn("resume265", self.report)

    def test_no_positive_frame_when_stale_revoked_or_demand_returns(self):
        for options, reason in ((dict(age=200), "stale idle evidence"),
                                (dict(final_fail=True), "retired"),
                                (dict(demand=True), "new demand")):
            with self.assertRaisesRegex(RuntimeError, reason):
                self.replay(**options)
            self.assertNotIn("publish", self.events)
            self.assertNotIn("send", self.report["resume265"])
            self.assertIn("publish_error", self.report)
