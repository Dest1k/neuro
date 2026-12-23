# SPDX-License-Identifier: MIT
"""Closed report arithmetic. No device, request or control command."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from resume_timing import RANKS, closed, measure


class Timing(unittest.TestCase):
    def setUp(self):
        us = 1_000
        proof = {r: dict(sequence=7, previous_done_ns=2, first_admitted_ns=9,
                         first_done_ns=11, last_tiles=32) for r in RANKS}
        handoff = {r: dict(settled_to_grant=178_000*us) for r in RANKS}
        self.resume = dict(proof=deepcopy(proof), handoff_ns=deepcopy(handoff))
        for row in proof.values():
            row["last_tiles"] += 8
        self.grant = dict(duty=[1000]*4, sequences=dict.fromkeys(RANKS, 7),
                          start_ns=179_000*us, end_ns=185_000*us,
                          writes={r: [(181_000+i*1000)*us, (182_000+i*1000)*us]
                                  for i, r in enumerate(RANKS)})
        self.report = dict(finished=True, handoff_ns=handoff,
                           fresh_begin_ns=5_000*us, fresh_end_ns=177_000*us,
                           frames=[{}, {}, dict(duty=[0]*4, sequences=dict.fromkeys(RANKS, 6)),
                                   self.grant, {}],
                           phases=[dict(name="cold"), dict(name="warmup"),
                                   dict(name="warm_hold", frame=2, request_end_ns=1_000*us),
                                   dict(name="resume", frame=3, workers=proof),
                                   dict(name="final", frame=4)])

    def test_deadline_is_last_write(self):
        self.assertEqual(measure(self.report, self.resume), dict(
            release_to_fresh_ns=4_000_000, fresh_ns=172_000_000,
            fresh_end_to_publish_ns=2_000_000, publish_to_write_ns=2_000_000,
            write_group_ns=4_000_000, fresh_to_last_write_ns=180_000_000,
            margin_180_ns=0, margin_200_ns=20_000_000))
        self.grant["writes"]["3"][1] += 1
        self.grant["end_ns"] += 1
        self.assertEqual(measure(self.report, self.resume)["margin_180_ns"], -1)

    def test_missing_or_changed_worker(self):
        for key in ("sequence", "first_done_ns", "first_admitted_ns", "previous_done_ns"):
            bad = deepcopy(self.resume)
            bad["proof"]["1"][key] += 1
            with self.assertRaises(ValueError):
                measure(self.report, bad)
        del self.grant["writes"]["3"]
        with self.assertRaises(ValueError):
            measure(self.report, self.resume)

    def test_bad_publication(self):
        for key, value in (("start_ns", True), ("start_ns", 1), ("end_ns", 190_000_000),
                           ("duty", [0]*4)):
            with self.assertRaises(ValueError):
                measure(dict(self.report, frames=[*self.report["frames"][:3],
                                                  {**self.grant, key: value}, {}]), self.resume)
        self.grant["writes"]["2"][0] -= 1
        with self.assertRaises(ValueError):
            measure(self.report, self.resume)

    def test_report_hash(self):
        with tempfile.TemporaryDirectory() as root:
            d = Path(root)
            (d/"worker-preserved").mkdir()
            (d/"preserved").mkdir()
            raw = json.dumps(self.report).encode()
            report = d/"worker-preserved/result.json"
            report.write_bytes(raw)
            (d/"preserved/wresume.json").write_text(json.dumps(self.resume))
            (d/"preserved/wstop.json").write_text(json.dumps(
                dict(group_empty=True, sha256=hashlib.sha256(raw).hexdigest())))
            self.assertEqual(closed(d), measure(self.report, self.resume))
            report.write_bytes(raw + b" ")
            with self.assertRaises(ValueError):
                closed(d)


if __name__ == "__main__":
    unittest.main()
