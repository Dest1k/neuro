# SPDX-License-Identifier: MIT
"""Check AUDIT321 from the two fence traces and archived counters.

P covers the four capture reads, S the four refresh reads. The byte bounds
assume append-only output. Time caps also require a common clock and each
row's stamp to precede or coincide with visibility. The actual read lengths
and component timings remain unknown. The model uses separate chosen cuts.
"""
import json
from pathlib import Path
import unittest


def load(name):
    return json.loads(Path(__file__).with_name(f"{name}-relative.json").read_bytes())


DATA = load("audit321")
BOUNDS = DATA["bounds"]
MODEL = DATA["model"]
FENCES = {"B59": load("fences301"), "B63": load("fences318")}
RANKS = {"0", "1", "2", "3"}
ROW = 37  # Complete NPROG1 records between these ACKs only.


class Audit321(unittest.TestCase):
    def test_fence_times_and_poll(self):
        self.assertEqual(set(BOUNDS), set(FENCES))
        for run, trace in FENCES.items():
            self.assertEqual([e["epoch"] for e in BOUNDS[run]], [1, 2])
            for e, fence, poll, fast in zip(BOUNDS[run], trace["fences"], trace["poll301"],
                                            trace["fast291"], strict=True):
                with self.subTest(run=run, epoch=e["epoch"]):
                    marks, parts = fence["marks"], fence["parts_ns"]
                    self.assertEqual(e["epoch"], marks["epoch"])
                    self.assertEqual([e["epoch"], e["fast291"]], fast)
                    self.assertIs(e["fast291"], True)
                    self.assertEqual(e["poll"], poll)
                    self.assertEqual(poll["epoch"], marks["epoch"])
                    self.assertEqual(poll["sleep"][0] + 1, marks["loops"])
                    p, s = marks["pause"], marks["still"]
                    pause, still = p[8] - p[7], s[5] - s[4]
                    self.assertEqual(e["durations_ns"], dict(
                        poll=p[7] - p[6], pause=pause, still=still, difference=pause - still,
                        pause_record=p[9] - p[8], outside=s[0] - p[9], still_setup=s[4] - s[0],
                        between=s[4] - p[8], start_gap=s[4] - p[7], end_gap=s[5] - p[7]))
                    self.assertEqual((pause, still), (parts["pause_audit"], parts["still_audit"]))
                    self.assertEqual(p[7] - p[6], parts["progress"] + marks["ready_ns"])
                    # The fence's "between" excludes the end of pause and start of still.
                    self.assertEqual(s[4] - p[8], parts["fenced"] + parts["between"] + s[4] - s[0])

    def test_rank_bounds(self):
        # The poll can parse an unterminated record. The successful fast path
        # subsequently requires both a closed prefix and a complete suffix.
        for run, epochs in BOUNDS.items():
            for e in epochs:
                self.assertEqual(set(e["ranks"]), RANKS)
                for key, r in e["ranks"].items():
                    with self.subTest(run=run, epoch=e["epoch"], rank=key):
                        ack = r["ack_end"]
                        low = ack + 2 * ROW
                        self.assertEqual(r["common_min"], low)
                        caps = [low, r["common_max_t"], r["still_max_t"], r["next_ack_start"]]
                        self.assertEqual(caps, sorted(caps))
                        for size in caps:
                            self.assertEqual((size - ack) % ROW, 0)
                        self.assertLessEqual(0, r["pending_max_t"])
                        self.assertLessEqual(r["pending_max_t"] * ROW, r["common_max_t"] - ack)
                        self.assertEqual(r["before_counts"]["NRESUME1"], 1)
                        self.assertNotIn("model_P", r)
                        self.assertNotIn("model_S", r)

    def test_aggregate_bounds(self):
        # Extremes give outer bounds. Simultaneous visibility at every rank
        # is unknown. The poll parse total is from an earlier set of reads.
        for run, expected in {"B59": [(296, 370), (370, 518)],
                              "B63": [(370, 444), (370, 444)]}.items():
            for e, limits in zip(BOUNDS[run], expected, strict=True):
                with self.subTest(run=run, epoch=e["epoch"]):
                    ranks = e["ranks"].values()

                    def total(key):
                        return sum(r[key] for r in ranks)

                    ack = total("ack_end")
                    self.assertEqual(e["ack_end_total"], ack)
                    low = ack + 4 * 2 * ROW
                    high_p, high_s = total("common_max_t"), total("still_max_t")
                    self.assertEqual(e["prefix_P"], [low, high_p])
                    self.assertEqual(e["still_S"], [low, high_s])
                    self.assertEqual(e["prefix_no_time"], [low, total("next_ack_start")])
                    self.assertEqual((high_s - low, total("next_ack_start") - low), limits)
                    self.assertEqual(e["tail_bytes"], [0, high_s - low])
                    self.assertEqual(e["tail_rows"], [0, (high_s - low) // ROW])
                    self.assertEqual(e["pending_rows"], [0, total("pending_max_t")])
                    prior = sum(r["before_counts"]["NPROG1"] for r in ranks)
                    self.assertEqual(e["progress_rows_P"], [prior + 8, prior + (high_p - ack) // ROW])
                    self.assertEqual(e["ndrain2"], sum(r["before_counts"]["NDRAIN2"] for r in ranks))
                    self.assertEqual(e["poll"]["parse"][2], low)

    def test_next_epoch(self):
        for run, expected in {"B59": (996, 1514), "B63": (996, 1588)}.items():
            first, second = BOUNDS[run]
            self.assertEqual(second["frame_count"], first["frame_count"] + 1)
            for key, a in first["ranks"].items():
                b = second["ranks"][key]
                self.assertEqual(b["ack_end"], a["next_ack_start"] + b["ack_line_bytes"])
                self.assertEqual(b["before_counts"]["NDRAIN2"], a["before_counts"]["NDRAIN2"] + 1)
                added = b["before_counts"]["NPROG1"] - a["before_counts"]["NPROG1"]
                self.assertEqual(added * ROW, a["next_ack_start"] - a["ack_end"])
            p1, p2 = first["prefix_P"], second["prefix_P"]
            self.assertEqual((p2[0] - p1[1], p2[1] - p1[0]), expected)

    def test_model_only(self):
        # These counts belong to the archived model with a reduced report.
        # Neither the cuts nor the serialized lengths were sampled live.
        self.assertEqual(set(MODEL), set(BOUNDS))
        for run, models in MODEL.items():
            for e, model in zip(BOUNDS[run], models, strict=True):
                with self.subTest(run=run, epoch=e["epoch"]):
                    self.assertEqual(model["epoch"], e["epoch"])
                    self.assertIs(model["fast"], True)
                    self.assertNotIn("durations_ns", model)
                    self.assertEqual(set(model["rank_slices"]), RANKS)
                    p = s = progress = pending = covered = 0
                    for key, cut in model["rank_slices"].items():
                        r = e["ranks"][key]
                        a, b = cut["capture_bytes"], cut["still_bytes"]
                        self.assertTrue(r["common_min"] <= a <= r["common_max_t"])
                        self.assertTrue(a <= b <= r["still_max_t"])
                        self.assertEqual((a - r["ack_end"]) % ROW, 0)
                        self.assertEqual(b - a, cut["added_bytes"])
                        self.assertEqual(b - a, cut["added_rows"] * ROW)
                        self.assertTrue(0 <= cut["pending_covered"] <= cut["pending_rows"] <= r["pending_max_t"])
                        self.assertTrue(0 <= cut["added_covered"] <= cut["added_rows"])
                        p += a
                        s += b
                        progress += r["before_counts"]["NPROG1"] + (a - r["ack_end"]) // ROW
                        pending += cut["pending_rows"]
                        covered += cut["added_covered"] + cut["pending_covered"]
                    full, fast = model["counts"]["pause"], model["counts"]["still"]
                    for side in (full, fast):
                        self.assertEqual(side["_read_output_calls"], 4)
                        self.assertEqual(side["_progress_calls"], 4)
                    self.assertEqual((full["_audit_calls"], fast["extend_calls"]), (1, 1))
                    self.assertEqual((full["_commands_calls"], full["_record_bytes_calls"]), (4, 4))
                    self.assertEqual(full["frames_checked"], 4 * e["frame_count"])
                    self.assertEqual(full["_check_hold_ack_calls"], e["ndrain2"])
                    self.assertEqual(full["event_rows"], e["ndrain2"] + 4)
                    # Both epochs check the drain observation opening warm_hold.
                    opening = BOUNDS[run][0]["ranks"].values()
                    self.assertEqual(full["bound_ack_calls"], 4)
                    self.assertEqual(full["bound_ack_line_bytes"], sum(r["ack_line_bytes"] for r in opening))
                    self.assertEqual((full["read_bytes"], full["records_bytes"], full["progress_bytes"]),
                                     (p, p, p))
                    self.assertEqual(full["progress_rows"], progress)
                    self.assertEqual((fast["prefix_comparisons"], fast["prefix_bytes"]), (8, 2 * p))
                    self.assertEqual((fast["read_bytes"], fast["progress_bytes"]), (s, s - p))
                    self.assertEqual(fast["progress_rows"] * ROW, s - p)
                    self.assertEqual(model["pending_rows"], pending)
                    self.assertEqual(model["extension_rows"], pending + fast["progress_rows"])
                    self.assertEqual(model["extension_rows_before_end"], covered)
                    self.assertEqual((full["frozen_calls"], fast["frozen_calls"]), (1, 2))
                    self.assertEqual(fast["reduced_report_seal_bytes"], 2 * full["reduced_report_seal_bytes"])


if __name__ == "__main__":
    unittest.main()
