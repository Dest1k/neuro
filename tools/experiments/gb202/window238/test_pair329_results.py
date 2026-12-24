# SPDX-License-Identifier: MIT
"""Recompute the aggregate claims from relative times. No platform access."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import meter326, residual

DATA = json.loads(Path(__file__).with_name("pair329-relative.json").read_bytes())


class Pair329Results(unittest.TestCase):
    def test_self_times(self):
        counts, groups = meter326.analyze(DATA)
        for f, stage, sizes, row in zip(DATA["probe288"]["fences"], groups, counts, DATA["epochs"], strict=True):
            edges = tuple(f["pause"][7:9] + f["still"][4:6])
            p, between, s, t1, t2, delta = residual.residual(edges, stage)
            self.assertEqual(list(sizes), row["counts"])
            self.assertEqual([p, s], row["residual_ns"])
            self.assertEqual(between, row["between_ns"])
            self.assertEqual([t1, t2], row["own_sums_thread_ns"])
            self.assertEqual(list(map(list, delta)), row["delta"])
            self.assertEqual(sum(row["own_sums_wall_ns"]) + p + between + s, edges[-1] - edges[0])
            self.assertEqual(edges[-1] - edges[0], row["edge_span_ns"])
            for part, label in enumerate(["pause", "still"]):
                self.assertEqual(list(map(list, stage[part])), row[label])
                self.assertEqual(sum(x[2] for x in stage[part]), row["own_sums_wall_ns"][part])
                self.assertEqual(edges[2*part+1] - edges[2*part], row["fence_durations_ns"][part])

    def test_legs(self):
        a, b = [DATA["legs"][k] for k in ("A53", "B64")]
        self.assertEqual(list(DATA["review26"].values()), [True]*9)
        for leg in (a, b):
            q, edges = leg["quality"], leg["bounds"]
            elapsed = edges["both_clients_ns"]
            self.assertEqual(q["elapsed_ns"], elapsed)
            self.assertEqual(q["total_completion_tokens"], 384)
            self.assertAlmostEqual(q["client_elapsed_tokens_s"], 384e9/elapsed)
            self.assertEqual(edges["to_second_body_ns"] + edges["from_second_body_to_last_finish_ns"], elapsed)
            self.assertLess(leg["ready_to_reply_ns"], 6_000_000_000)
            for c, t in zip(q["clients"], leg["client_ns"], strict=True):
                self.assertEqual(c["max_gap"], max(c["group_gaps"]))
                self.assertEqual((len(c["group_gaps"]), c["groups"], c["usage_count"]), (32, 33, 34))
                self.assertEqual(c["start_to_content"], t["content_first"])
                self.assertEqual(c["body_to_content"], t["content_first"] - t["body"])
        self.assertEqual(b["bounds"]["both_clients_ns"]-a["bounds"]["both_clients_ns"], 297482353)
        self.assertEqual([y["content_first"] - x["content_first"] for x, y in
                          zip(a["client_ns"], b["client_ns"], strict=True)], [171212340, 289124945])

    def test_rates_and_return(self):
        work, ranks = DATA["work"], DATA["ranks"]
        self.assertEqual(len(ranks), 4)
        for key in ("classified_cancelled", "classified_completions", "classified_tiles", "local_receipts_verified"):
            self.assertEqual(sum(x[key] for x in ranks), work[key])
        self.assertFalse(any(work[k] for k in ("pool_acceptance_checked", "independent_credit", "full_unique_credit")))
        rows, cols, k, height, width = DATA["shape"]
        for rank in ranks:
            self.assertEqual(rank["classified_tiles"] * height * width, rank["classified_completions"] * rows * cols)
        units = rows * cols * k / 1000
        self.assertAlmostEqual(sum(x["classified_completions"]*units/x["active_ns"] for x in ranks),
                               work["classified_rates"]["active_th_s"])
        self.assertAlmostEqual(work["classified_completions"]*units/DATA["elapsed_ns"],
                               work["classified_rates"]["elapsed_th_s"])
        self.assertEqual(max(r["group_handoff_ns"]["to_ack_ns"][0] for r in ranks), 1203220)
        self.assertEqual(max(r["group_handoff_ns"]["to_read_ns"][0] for r in ranks), 1467349)
        delay = DATA["resume_from_last_delivery_ns"]
        self.assertEqual(delay["audit_end"] - delay["hold_last"], 86302901)
        self.assertEqual(delay["all_done_once"] - delay["fresh_begin"], 101638884)
        self.assertEqual(delay["all_done_once"], 392638712)


if __name__ == "__main__":
    unittest.main()
