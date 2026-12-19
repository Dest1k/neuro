# SPDX-License-Identifier: MIT
"""Four-group NSTEP2 TSV fixture with different baselines and signed effects."""
import sys
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from experiments.gb202.rollover_cost import summarize


def fixture():
    # The final attempt has both flags. Assign its missing gap to this group.
    keys = [(int(i % 61 == 0), int(i % 64 == 0)) for i in range(3905)]
    rows = []
    for (ev, roll), count in Counter(keys).items():
        host = dict(wait=1, claim_reserve=10 + 20 * ev + (-3 if ev else 5) * roll,
                    prepare=2 + 11 * roll, admission=6, callback=100, postcheck=1, finish=1)
        issue = dict(read_frame=2 + roll, enqueue_panel=10, enqueue_scan=4,
                     copy_index=70, sync_index=3)
        stream = dict(upload_noise=10, fullk=50, scan=3, read_index=7, winner=0)
        for plane, spans in (("host", host), ("issue", issue), ("stream", stream if ev else {})):
            for stage, value in spans.items():
                rows.append([ev, roll, count, count - int((ev, roll) == keys[-1]),
                             88, plane, stage, value])
    return rows


def calculate(rows):
    header = "events rollover count gap_count mean_gap_us plane stage mean_us"
    return summarize(["\t".join(header.split())] + ["\t".join(map(str, row)) for row in rows])


class RolloverTest(unittest.TestCase):
    def test_stratified_deltas_and_exclusions(self):
        rows = fixture()
        result = calculate(rows)
        self.assertEqual(result, calculate(reversed(rows)))
        self.assertEqual([g["count"] for g in result["groups"]], [3780, 60, 63, 2])
        self.assertEqual([s["delta_us"]["claim_reserve"] for s in result["by_events"]], [5, -3])
        delta = result["contribution_us_per_attempt"]
        self.assertAlmostEqual(delta["claim_reserve"], (5 * 60 - 3 * 2) / 3905)
        self.assertAlmostEqual(delta["prepare"], 11 * 62 / 3905)
        self.assertAlmostEqual(delta["host_total"], (16 * 60 + 8 * 2) / 3905)
        self.assertAlmostEqual(delta["read_frame"], 62 / 3905)
        self.assertAlmostEqual(result["mean_us"]["read_frame"], 2 + 62 / 3905)
        self.assertEqual(result["groups"][0]["mean_us"]["host_total"], 121)

    def test_invalid_layout(self):
        rows = fixture()
        for bad in (rows[:-1], rows + rows[:1], [r for r in rows if r[:2] != [1, 0]],
                    rows + [[*rows[0][:5], "host", "unknown", 1]]):
            with self.assertRaises(ValueError):
                calculate(bad)

    def test_invalid_values(self):
        for index, value in ((0, 2), (2, 0), (3, 0), (4, "None"), (7, "nan"), (7, "inf"), (7, -1)):
            rows = fixture()
            rows[0][index] = value
            with self.subTest(index=index, value=value), self.assertRaises(ValueError):
                calculate(rows)

    def test_frequency_and_last_gap(self):
        for index in (2, 3):
            rows = fixture()
            for row in rows:
                if row[:2] == [1, 1]:
                    row[index] += 1
                if row[:2] == [0, 0]:
                    row[index] -= 1
            with self.assertRaises(ValueError):
                calculate(rows)

    def test_invalid_nested_spans_or_cuda(self):
        for name, value in (("read_frame", 7), ("copy_index", 99), ("winner", 1), ("fullk", 0)):
            rows = fixture()
            next(row for row in rows if row[6] == name)[7] = value
            with self.subTest(name=name), self.assertRaises(ValueError):
                calculate(rows)


if __name__ == "__main__":
    unittest.main()
