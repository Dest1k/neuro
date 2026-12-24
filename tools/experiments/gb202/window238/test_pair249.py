# SPDX-License-Identifier: MIT
from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import bindings, bundle, pair249, timing

ROOTS = {k: os.getenv("WINDOW238_" + k) for k in
         ("ARCHIVE", "SESSION", "OPERATOR", "RETIRE", "GATEWAY_SOURCE")}


class Pair(unittest.TestCase):
    def test_budget(self):
        for leg, alarm in (("A", 120), ("B", 192)):
            plan = pair249.schedule(leg)
            self.assertEqual(plan.alarm_s, alarm)
            self.assertEqual(plan.total_s - alarm, 214)
            self.assertEqual(plan.reserve_ns, 212_750_000_000)
            self.assertEqual(plan.issue_s, plan.total_s + 150)
            self.assertEqual(plan.stages["client"] - plan.stages["exchange"], 8)
        b = pair249.schedule("B")
        self.assertEqual(b.stages["commit"] - b.stages["cool"], 100)
        with self.assertRaises(ValueError):
            pair249.schedule("G")

    def test_pin_only_the_added_option(self):
        def spec(body):
            return [len(body), sha256(body).hexdigest()]
        def template(body):
            return body[:-1] + b',"request_id":"' + b"0"*32 + b'"}'
        old = b'{"stream_options":{"include_usage":true},"stream":true}'
        now = b'{"stream_options":{"include_usage":true,"continuous_usage_stats":true},"stream":true}'
        prev = dict(wire=spec(old), template=spec(template(old)))
        self.assertEqual(pair249.request_pins(now, old, prev),
                         dict(wire=spec(now), template=spec(template(now))))
        for bad in (old, now + b" ", now.replace(b":true", b":false")):
            with self.assertRaises(ValueError):
                pair249.request_pins(bad, old, prev)
        with self.assertRaises(ValueError):
            pair249.request_pins(now, old, dict(prev, template=spec(old)))

    @unittest.skipUnless(all(ROOTS.values()), "provide pinned operator and gateway snapshots")
    def test_both_pinned_bundles(self):
        def read(k):
            return Path(ROOTS[k]).read_text()
        clients = []
        for leg, case in (("B", "b48"), ("A", "a42")):
            plan = pair249.schedule(leg)
            root = Path(ROOTS["ARCHIVE"]) / case
            before = {k: (root / k).read_bytes().decode() for k in bindings.REQUIRED}
            if leg == "B":
                with self.assertRaisesRegex(ValueError, "insufficient budget"):
                    timing.adapt(before, replace(plan, warmup_s=0))
            built, _ = bundle.build(plan, before, session_source=read("SESSION"),
                                    operator_source=read("OPERATOR"), retire_source=read("RETIRE"),
                                    gateway_bytes=Path(ROOTS["GATEWAY_SOURCE"]).read_bytes())
            source = (root / "release/client.py").read_bytes()
            out = pair249.configure_request(built, source)
            job = out["release/job.py"]
            self.assertEqual(job.count("len(data)==expected['template'][0]"), 3)
            self.assertIn("entry['rid'],expected['template'][0],stamp", job)
            self.assertIn(sha256(job.encode()).hexdigest(), out["release/post.py"])
            self.assertIn(sha256(out["release/responder52.py"].encode()).hexdigest(), job)
            self.assertIn("len(prepared),hashlib.sha256(prepared).hexdigest()", job)
            with self.assertRaises(ValueError):
                pair249.configure_request(out, source)
            if leg == "B":
                self.assertIn("assert left58(EARLY58['commit'])>90*NS", job)
                worker = (root / "release/worker25.py").read_bytes()
                self.assertEqual(sha256(worker).hexdigest(),
                                 "d19e0c0e75619f7711110edcc98bc037a2aaa780c5bb859d004a1a0edd2ff18b")
                self.assertIn(b"self.until = clock() + 90 * NS", worker)
                self.assertIn(b"self._live(70_450 * MS)", worker)
            clients.append(out["release/client.py"])
        self.assertEqual(*clients)
