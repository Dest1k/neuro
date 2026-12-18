"""Synthetic bench_panel_rate JSON and NSTEP2 records. No GPU or network."""
from collections import Counter
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from attempt_profile import timings
from experiments.gb202 import rates


def timing(attempts):
    # Enumerate attempts independently of the verifier's count formulas.
    keys = [4 * int(i % 61 == 0) + int(i % 64 == 0) for i in range(attempts - 256)]
    records = []
    for key, count in sorted(Counter(keys).items()):
        gaps = count - int(key == keys[-1])
        host = [v * count for v in (100, 200, 300, 400, 90000 + key * 1000, 100, 200)]
        device = [v * count for v in (100, 60000 + key * 1000, 300, 200, 0)] if key & 4 else [0] * 5
        issue = [v * count for v in (200, 50, 100, 100, 40000)]
        fields = [key, count, *host, gaps, gaps * 1300, *device, *issue]
        records.append("NSTEP2 " + " ".join(map(str, fields)))
    return timings("\n".join(records).encode(), attempts)


def report(mode, index):
    def work(attempts, duration):
        return dict(attempts=attempts, checked_tiles=attempts * 61440,
                    th_s=attempts * 32212254720 / 1e12 / duration)

    elapsed = 6.1 + index / 100
    attempts = 52000 - 1000 * index
    flags = dict(rows=1536, batch=mode == "B", controlled=mode != "B", pipe=mode != "B")
    steady = dict(**work(31000 - 500 * index, 3.9), start_s=2.03, end_s=5.93,
                  seconds=3.9, samples=79, warmup_seconds=2)
    row = dict(**flags, **work(attempts, elapsed), cols=5120, configured_seconds=6,
               configured_th_s=work(attempts, 6)["th_s"], job_seconds=elapsed, steady=steady,
               attempts_s=attempts / elapsed, rolling_samples=[])
    if mode != "B":
        row.update(pipe_closed_at_exit=index == 3, pipe_sequence=101)
    if mode == "T":
        row["timing"] = timing(attempts)
    return dict(**flags, device=0, executable_sha256=rates.KIT, pool_acceptance_checked=False,
                samples=[row], median_wall_th_s={"5120": row["th_s"]})


class RateTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.paths = [root / f"{i}.json" for i in range(6)]
        self.data = [report(mode, i) for i, mode in enumerate("BCTTCB")]
        for path, obj in zip(self.paths, self.data):
            path.write_text(json.dumps(obj), encoding="utf-8")

    def test_reversed_pairs_and_distinct_clocks(self):
        result = rates.compare(self.paths)
        self.assertEqual(result["mac_per_attempt"], 32212254720)
        forward, reverse = result["paired_ratios"]
        self.assertEqual((forward["order"], reverse["order"]), ("BCT", "TCB"))
        self.assertAlmostEqual(forward["wall"]["C/B"], (51000 / 6.11) / (52000 / 6.10))
        self.assertAlmostEqual(forward["steady"]["C/B"], 30500 / 31000)
        self.assertAlmostEqual(reverse["steady"]["T/C"], 29500 / 29000)
        self.assertAlmostEqual(reverse["steady"]["T/B"], 29500 / 28500)
        self.assertTrue(result["runs"][3]["pipe_closed_at_exit"])
        profile = result["runs"][2]["nstep_after_attempt_warmup"]
        self.assertEqual(profile["measured"], 50000 - 256)
        self.assertAlmostEqual(profile["mean_gap_us"], 1.3)
        count = profile["event_samples"]
        self.assertAlmostEqual(profile["mean_stream_us"]["fullk"], 64 + len(range(0, count, 64)) / count)
        self.assertAlmostEqual(profile["mean_issue_us"]["read_frame"], .2)

    def test_last_gap_at_stride_and_series_edges(self):
        for measured in (1, 2, 61, 62, 64, 65, 3904, 3905):
            with self.subTest(measured=measured):
                total = measured + 256
                parsed = rates.profile(timing(total), total, 6)
                self.assertEqual(parsed["event_samples"], len(range(0, measured, 61)))
                if measured == 1:
                    self.assertIsNone(parsed["mean_gap_us"])
                else:
                    self.assertAlmostEqual(parsed["mean_gap_us"], 1.3)

    def test_missing_reordered_or_reused_reports(self):
        paths = self.paths
        for bad in (paths[:-1], paths[:1] + [paths[2], paths[1]] + paths[3:], paths[1:] + paths[:1],
                    paths[:3] + [paths[2]] + paths[4:]):
            with self.assertRaises(ValueError):
                rates.compare(bad)
        paths[3].write_text('{"device":0,"device":0}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "duplicate JSON"):
            rates.compare(paths)

    def test_corrupt_summary(self):
        obj = self.data[2]
        row = obj["samples"][0]
        steady = row["steady"]
        for target, key, value in (
            (obj, "executable_sha256", "0" * 64), (obj, "device", False),
            (obj, "pool_acceptance_checked", True), (obj, "samples", [row, row]),
            (obj, "median_wall_th_s", {"5120": steady["th_s"]}),
            (row, "pipe", False), (row, "pipe_sequence", 1), (row, "cols", 8192),
            (row, "configured_seconds", 8), (row, "configured_th_s", row["th_s"]),
            (row, "attempts_s", 1), (row, "job_seconds", 5), (row, "checked_tiles", 0),
            (steady, "warmup_seconds", 0), (steady, "start_s", 2.26), (steady, "end_s", 6),
            (steady, "seconds", 4), (steady, "samples", 4), (steady, "th_s", float("nan")),
            (steady, "attempts", True), (steady, "checked_tiles", 1),
        ):
            with self.subTest(field=key), self.assertRaises(ValueError):
                old = target[key]
                target[key] = value
                try:
                    rates.sample(obj, "T")
                finally:
                    target[key] = old

    def test_incomplete_or_impossible_nstep(self):
        obj = self.data[2]
        profile = obj["samples"][0]["timing"]
        group, _, sampled, _ = profile["groups"]
        for target, key, value in (
            (profile, "warmup_attempts", 2), (profile, "stride", 60), (profile, "measured", 30000),
            (profile, "event_samples", 2), (profile, "groups", [group] * 4),
            (group, "count", 1), (group, "hit", True), (group, "mean_gap_us", -1),
            (group, "gap_count", 1), (group["mean_issue_us"], "read_frame", 12),
            (group["mean_issue_us"], "sync_index", 200), (group["mean_host_us"], "wait", 1e6),
            (sampled["mean_stream_us"], "fullk", 0), (sampled["mean_stream_us"], "winner", 1),
        ):
            old = target[key]
            target[key] = value
            with self.subTest(field=key), self.assertRaises(ValueError):
                rates.sample(obj, "T")
            target[key] = old
        with self.assertRaises(ValueError):
            rates.sample(obj, "C")
        with self.assertRaises(ValueError):
            rates.sample(self.data[1], "T")


if __name__ == "__main__":
    unittest.main()
