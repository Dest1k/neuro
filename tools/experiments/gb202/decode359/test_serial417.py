# SPDX-License-Identifier: MIT
import json
import os
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "live19"), str(HERE.parent / "isolate64")]
from serial417 import captures, describe, phase_bounds, summarize
from service414 import CONTENT, PROFILE


class Serial(unittest.TestCase):
    def setUp(self):
        self.plans, self.events = {}, {}
        for role, ch, offset in (("OBS", "a", 0), ("Q", "b", 100)):
            plan = dict(rid=ch*32, body_sha256=ch*64, prompt_tokens=371,
                        completion_tokens=192, answer_correct=True, assignment_match=True)
            self.plans[role] = plan
            first = offset + (28 if role == "OBS" else 24)
            r = dict(plan, profile_sha256=PROFILE, content_sha256=CONTENT, error=None,
                     digest_match=True, ok=True, error_free=True, http_status=200,
                     max_tokens=192, finish_reason="length", stream_id_consistent=True,
                     cached_tokens=0, reasoning_tokens=0, start_ns=offset+1,
                     headers_sent_ns=offset+2, interim_ns=offset+3, body_ns=offset+8,
                     sent_ns=offset+10, headers_ns=offset+16, content_first_ns=first,
                     content_last_ns=offset+42, finish_reason_ns=offset+42,
                     usage_ns=offset+43, done_ns=offset+44, body_end_ns=offset+45,
                     eof_ns=offset+46, finish_ns=offset+47,
                     chunk_ns=[first, offset+35, offset+42],
                     usage_samples=[[offset+18, 0], [first, 64], [offset+35, 136], [offset+42, 192]])
            self.events[role] = dict(rid=plan["rid"], code=0, report=r, at=offset+50)
        self.r = self.events["OBS"]["report"]

    def result(self, **kw):
        return summarize(self.events, self.plans, verified=kw.get("verified", True),
                         same_recipe=kw.get("same_recipe", True))

    def test_serial(self):
        data = self.result()
        self.assertIsNone(data["pilot_within_bounds"])
        self.assertIsNone(data["tail_acceptance"])
        self.assertEqual(data["observer_minus_q"]["ttfc_ns"], 4)
        obs = data["measurements"]["OBS"]
        self.assertEqual((obs["ttfc_ns"], obs["continue_to_body_ns"],
                          obs["sent_to_first_ns"], obs["worst_gap_ns"]), (27, 5, 18, 7))
        self.assertNotIn("a"*32, json.dumps(data))
        self.assertNotIn("body_sha256", json.dumps(data))

    def test_unmatched(self):
        self.assertIsNone(self.result(same_recipe=False)["observer_minus_q"])
        for cached in (256, None):
            self.r["cached_tokens"] = cached
            self.assertIsNone(self.result()["observer_minus_q"])

    def test_no_group_inference(self):
        for fault in (dict(usage_samples=[]), dict(reasoning_tokens=None),
                      dict(chunk_ns=[28, 42]), dict(reasoning_first_ns=19)):
            with self.subTest(fault=fault):
                self.setUp()
                self.r.update(fault)
                data = self.result()
                self.assertIsNone(data["observer_minus_q"]["p95_gap_ns"])
                self.assertEqual(data["measurements"]["OBS"]["ttfc_ns"], 27)

    def test_unconfirmed(self):
        with self.assertRaises(ValueError):
            self.result(verified=1)
        self.events["OBS"]["at"] = 102
        with self.assertRaises(ValueError):
            self.result()

    def test_reject_swaps_and_reuse(self):
        self.events["Q"], self.events["OBS"] = self.events["OBS"], self.events["Q"]
        with self.assertRaises(ValueError):
            self.result()
        self.plans["Q"] = self.plans["OBS"]
        with self.assertRaises(ValueError):
            self.result()

    def test_reject_bad_stream(self):
        for fault in (dict(body_ns=3), dict(eof_ns=48), dict(cached_tokens=True),
                      dict(content_sha256="wrong"), dict(error="lost")):
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                self.setUp()
                self.r.update(fault)
                self.result()

    def record(self, role):
        return dict(target=role, seal="seal", cid="container-"+role, inv="activation-"+role,
                    plan=self.plans[role], partial=False, event=self.events[role],
                    clocks=dict(before=dict(boot_before_ns=1, monotonic_ns=1, boot_after_ns=2),
                                after=dict(boot_before_ns=51, monotonic_ns=50, boot_after_ns=52)))

    def test_bind_records(self):
        rows = {k: self.record(k) for k in ("OBS", "Q")}
        activations = {k: ("container-"+k, "activation-"+k) for k in rows}
        def compare():
            return captures(rows, seal="seal", plans=self.plans, activations=activations,
                            verified=True, same_recipe=True)
        self.assertEqual(self.result(), compare())
        for fault in (dict(partial=True), dict(inv="activation-Q"), dict(seal="different")):
            rows["OBS"] = dict(self.record("OBS"), **fault)
            with self.assertRaises(ValueError):
                compare()

    def test_missing_domain(self):
        for domain in (None, "", "wrong"):
            row = self.record("OBS")
            row["clocks"]["before"]["domain"] = "clock-domain"
            result = phase_bounds(row, [], align=None, domain=domain, verified=True)
            self.assertEqual(result["status"], "unknown")

    @unittest.skipUnless(os.getenv("NEURO_ALIGN_SOURCE"), "provide the ALIGN416 worktree")
    def test_clock_mapping(self):
        source = Path(os.environ["NEURO_ALIGN_SOURCE"])
        sys.path[:0] = [str(source / "align416"), str(source / "slicetime403")]
        from align416 import analyze_client_window
        from test_align416 import report
        row = self.record("OBS")
        lines = list(map(json.dumps, [dict(event="bound", origin_monotonic_ns=1),
                                     report([3, 10, 47]), dict(event="end")]))
        result = phase_bounds(row, lines, align=analyze_client_window,
                              domain="clock-domain", verified=True)
        self.assertEqual(result["status"], "bounded")
        self.assertEqual(result["outer"], dict(start_ns=5, end_ns=45))
        self.assertEqual(result["inner"], dict(start_ns=7, end_ns=43))
        self.assertEqual(result["inner_analysis"]["outcome"], "exact")
        self.assertEqual(result["inner_analysis"]["phases"],
                         result["outer_analysis"]["phases"])

    @unittest.skipUnless(os.getenv("NEURO_CLOSED_CONTROL"), "supply closed synthetic controls")
    def test_individual_archived_clients_only(self):
        root = Path(os.environ["NEURO_CLOSED_CONTROL"])
        plans = json.loads((root / "spent.json").read_bytes())["clients"]
        self.assertEqual(len(plans), 2)
        for i, entry in enumerate(plans, 1):
            event = json.loads((root / f"client-{i}-exited.json").read_bytes())
            stats = describe(event, entry)
            self.assertEqual(stats["cached_tokens"], 256)
            self.assertGreater(stats["groups"], 1)
            self.assertGreater(stats["ttfc_ns"], stats["sent_to_first_ns"])


if __name__ == "__main__":
    unittest.main()
