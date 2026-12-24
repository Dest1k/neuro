# SPDX-License-Identifier: MIT
"""Check the two B63 model slices without running either audit branch.

MATCH328 recorded identical tags and nesting for both epochs. All trace
coordinates are event indices scaled by 3 and 2. They measure no latency.
"""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import meter326


MATCH = json.loads(Path(__file__).with_name("match328-relative.json").read_bytes())["B63"]
MODELS = json.loads(Path(__file__).with_name("audit321-relative.json").read_bytes())["model"]["B63"]
EPOCHS = MATCH["epochs"]


def logical_report():
    # Build only the fields read by analyze. Give each stage a synthetic fence
    # exactly as wide as its final logical mark, with no source timestamps.
    a, b = MATCH["logical_step"]
    blocks, fences, fast = [], [], []
    for row in EPOCHS:
        epoch = row["epoch"]
        spans = [[[tag, a * i, b * i] for i, tag in enumerate(tags, 1)] for tags in MATCH["tags"]]
        blocks.append([epoch, spans, row["counters"]])
        pause_end = spans[0][-1][1]
        still_end = pause_end + spans[1][-1][1]
        fences.append(dict(epoch=epoch, pause=[0] * 8 + [pause_end] * 2,
                           still=[pause_end] * 5 + [still_end] * 3))
        fast.append([epoch, row["fast"]])
    return dict(finished=True, fast291=fast, audit326=[1, blocks], probe288=dict(fences=fences))


class Match328(unittest.TestCase):
    def test_reads_and_counters_by_rank(self):
        self.assertEqual([e["epoch"] for e in EPOCHS], [1, 2])
        for e, model in zip(EPOCHS, MODELS, strict=True):
            with self.subTest(epoch=e["epoch"]):
                self.assertEqual(e["epoch"], model["epoch"])
                # Equality flags record the archived comparison. Its private
                # inputs and digests are outside the scope of this projection.
                for flag in ("control_equal", "only_last_changed", "fast"):
                    self.assertIs(e[flag], True)
                self.assertIs(model["fast"], True)
                full, fast = model["counts"]["pause"], model["counts"]["still"]
                self.assertEqual(4 * e["frames"], full["frames_checked"])
                self.assertEqual(e["seal_bytes"], full["reduced_report_seal_bytes"])
                p_reads, s_reads = e["reads"]
                self.assertEqual((len(p_reads), len(s_reads)), (full["_read_output_calls"],
                                                               fast["_read_output_calls"]))
                self.assertEqual(set(model["rank_slices"]), {"0", "1", "2", "3"})
                for rank, counter, p, s in zip(range(4), e["counters"], p_reads, s_reads, strict=True):
                    cut = model["rank_slices"][str(rank)]
                    self.assertEqual(p, [rank, cut["capture_bytes"]])
                    self.assertEqual(s, [rank, cut["still_bytes"]])
                    self.assertEqual(s[1] - p[1], cut["added_bytes"])
                    covered = cut["pending_covered"] + cut["added_covered"]
                    self.assertEqual(counter, [e["epoch"], rank, p[1], s[1], cut["pending_rows"],
                                               cut["added_rows"], covered])

    def test_independent_totals(self):
        for e, model, outside in zip(EPOCHS, MODELS, (2, 1), strict=True):
            with self.subTest(epoch=e["epoch"]):
                p, s = (sum(size for _, size in reads) for reads in e["reads"])
                cuts = model["rank_slices"].values()
                pending = sum(c["pending_rows"] for c in cuts)
                added = sum(c["added_rows"] for c in cuts)
                held = sum(c["pending_covered"] for c in cuts)
                new = sum(c["added_covered"] for c in cuts)
                self.assertEqual((held, new), (4, 4))
                self.assertEqual(pending + added - held - new, outside)
                self.assertEqual(e["independent_totals"], [p, s, 2*p, s-p, pending, added, held+new])
                full, fast = model["counts"]["pause"], model["counts"]["still"]
                self.assertEqual(e["independent_totals"],
                                 [full["read_bytes"], fast["read_bytes"], fast["prefix_bytes"],
                                  fast["progress_bytes"], model["pending_rows"], fast["progress_rows"],
                                  model["extension_rows_before_end"]])

    def test_independent_nesting(self):
        self.assertEqual(MATCH["logical_step"], [3, 2])
        # Each call spans the gaps between its entry and exit. Subtract the
        # whole interval of each immediate child exactly once.
        for tags, expected, length in zip(MATCH["tags"], MATCH["independent_nesting"], (38, 40), strict=True):
            self.assertEqual(len(tags), length)
            stack, counts = [], {}
            for i, tag in enumerate(tags, 1):
                if tag > 0:
                    stack.append([tag, i, 0])
                else:
                    label, start, children = stack.pop()
                    self.assertEqual(label, -tag)
                    width = i - start
                    if stack:
                        stack[-1][2] += width
                    row = counts.setdefault(label, [label, 0, 0, 0])
                    row[1] += 1
                    row[2] += 3 * (width - children)
                    row[3] += 2 * (width - children)
            self.assertEqual(stack, [])
            self.assertEqual(sorted(counts.values()), expected)
            self.assertEqual(sum(r[2] for r in expected), 3 * (length - 1))
            self.assertEqual(sum(r[3] for r in expected), 2 * (length - 1))

    def test_analyze_logical_marks(self):
        report = json.loads(json.dumps(logical_report(), separators=(",", ":"), sort_keys=True))
        totals, nesting = meter326.analyze(report)
        expected = tuple(tuple(map(tuple, stage)) for stage in MATCH["independent_nesting"])
        for e, sums, spans in zip(EPOCHS, totals, nesting, strict=True):
            self.assertEqual(sums, tuple(e["independent_totals"]))
            self.assertEqual(spans, expected)

    def test_short_logical_fence_rejected(self):
        for epoch in (0, 1):
            for stage, end in (("pause", 8), ("still", 5)):
                with self.subTest(epoch=epoch+1, stage=stage):
                    report = logical_report()
                    report["probe288"]["fences"][epoch][stage][end] -= 1
                    with self.assertRaises(ValueError):
                        meter326.analyze(report)


if __name__ == "__main__":
    unittest.main()
