"""Synthetic bench_panel_rate JSON and NSTEP2 records. No GPU or network."""
import base64
import copy
import hashlib
import json
import math
import sys
import tempfile
import unittest
from collections import Counter
from itertools import permutations
from pathlib import Path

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


def with_host_effects(attempts, base, shift):
    """Set distinct host-stage means while keeping every verifier constraint."""
    data = timing(attempts)
    for group in data["groups"]:
        events = group["events"]
        offset = shift[events] if group["rollover"] else 0.0
        for i, name in enumerate(group["mean_host_us"]):
            group["mean_host_us"][name] = base[events] + offset * (i + 1) + i * 0.25
    return data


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


def attachment(data):
    return {"data": base64.b64encode(data).decode(), "sha": hashlib.sha256(data).hexdigest()}


def lines(rows):
    return attachment(b"".join(json.dumps(row).encode() + b"\n" for row in rows))


def archive(paths):
    # Operator timestamps are pairs [wall seconds, monotonic nanoseconds].
    def stamp(s):
        return [s + 1700000000, round(s * 1e9)]

    tags = {name: {"t": stamp(t), "inv": "a" * 32} for t, name in enumerate(
        ("enter", "hold", "ready", "go", "granted"), 1)}
    tags["enter"]["op"] = "live"
    tags["ready"].update(devices=[0], guarded=[0, 1, 2, 3], foreign=0, end=stamp(120)[0])
    order = ["b1", "c1", "t1", "t2", "c2", "b2"]
    tags.update(mapping={"t": stamp(6), "ordinal": 0, "uuid_sha": "b" * 64},
                series={"t": stamp(7), "order": order}, clear=stamp(56),
                complete={"t": stamp(57), "incoming": 0, "unknown": 0},
                post={"t": stamp(58), "inv": "a" * 32}, release={"t": stamp(59), "inv": "a" * 32})
    files, nv, freq, ctx = {}, [], [], []
    for i, stage in enumerate(order):
        key, start, pid = "-" + stage, 8 + i * 8, 100 + i * 2
        out = files[key + ".stdout"] = attachment(paths[i].read_bytes())
        err = files[key + ".stderr"] = attachment(b"")
        tags[key + ".start"] = stamp(start)
        tags[key + ".end"] = {"start": stamp(start), "end": stamp(start + 7), "pid": pid, "rc": 0,
                              "out": out["sha"], "err": err["sha"]}
        tags[key + ".clear"] = {"t": stamp(start + 7.5), "ppid": pid, "pid": pid + 1,
                                "parent_birth": pid, "birth": pid + 1, "observed": 2}
        for delta in (1, 5):
            t = stamp(start + delta)[1]
            nv.append([t, t + 1, 0, [[4096, 70, 200000, 95, 0]] * 4])
            freq.append([t + 2, t + 3, 0, 2400])
            ctx.append([t + 4, t + 5, [[pid + 1, 512], None, None, None]])
        end = stamp(start + 7)[1]
        ctx.append([end + 2, end + 3, [None] * 4])
    files.update({".ctx": lines(ctx), ".nv": lines(nv), ".freq": lines(freq)})
    return {"tags": tags, "files": files, "rc": None}


class RateTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.paths = [root / f"{i}.json" for i in range(6)]
        self.data = [report(mode, i) for i, mode in enumerate("BCTTCB")]
        for path, obj in zip(self.paths, self.data):
            path.write_text(json.dumps(obj), encoding="utf-8")

    def test_reversed_pairs_and_distinct_clocks(self):
        result = rates.compare(self.paths)
        self.assertNotIn("operator_series", result)
        self.assertEqual(result["mac_per_attempt"], 32212254720)
        forward, reverse = result["paired_ratios"]
        self.assertEqual((forward["order"], reverse["order"]), ("BCT", "TCB"))
        self.assertAlmostEqual(forward["wall"]["C/B"], (51000 / 6.11) / (52000 / 6.10))
        self.assertAlmostEqual(forward["steady"]["C/B"], 30500 / 31000)
        self.assertAlmostEqual(reverse["steady"]["T/C"], 29500 / 29000)
        self.assertAlmostEqual(reverse["steady"]["T/B"], 29500 / 28500)
        self.assertTrue(result["runs"][3]["pipe_closed_at_exit"])
        for run in result["runs"]:
            if run["mode"] == "T":
                profile = run["nstep_after_attempt_warmup"]
                self.assertEqual(len(profile["groups"]), 4)
                measured = self.data[run["position"] - 1]["samples"][0]["attempts"] - 256
                counts = Counter(i % 61 == 0 for i in range(0, measured, 64))
                for events, row in zip((False, True), profile["rollover_host_effect"], strict=True):
                    self.assertIs(row["events"], events)
                    self.assertEqual(row["rollover_true_count"], counts[events])
                    self.assertEqual(row["delta_mean_host_us"]["callback"], 1.0)
                    self.assertAlmostEqual(row["contribution_us_per_measured_attempt"]["callback"],
                                           counts[events] / measured)
            else:
                self.assertNotIn("nstep_after_attempt_warmup", run)
        profile = result["runs"][2]["nstep_after_attempt_warmup"]
        self.assertEqual(profile["measured"], 50000 - 256)
        self.assertAlmostEqual(profile["mean_gap_us"], 1.3)
        count = profile["event_samples"]
        self.assertAlmostEqual(profile["mean_stream_us"]["fullk"], 64 + len(range(0, count, 64)) / count)
        self.assertAlmostEqual(profile["mean_issue_us"]["read_frame"], .2)

    def bound(self, doc, paths=None, digest=None):
        path = self.paths[0].parent / "operator.json"
        data = json.dumps(doc).encode()
        path.write_bytes(data)
        return rates.compare(paths or self.paths, archive=path,
                             archive_sha256=digest or hashlib.sha256(data).hexdigest())

    def test_operator_binding_and_same_mode_permutations(self):
        doc = archive(self.paths)
        result = self.bound(doc)
        self.assertEqual(result["operator_series"]["completed_runs"], 6)
        self.assertEqual(result["operator_series"]["gpu0_observations"], 12)
        self.assertNotIn("uuid_sha", json.dumps(result))
        with self.assertRaises(ValueError):
            self.bound(doc, digest="0" * 64)
        for i in range(3):
            swapped = self.paths.copy()
            swapped[i], swapped[5 - i] = swapped[5 - i], swapped[i]
            with self.subTest(first=i), self.assertRaises(ValueError):
                self.bound(doc, swapped)

    def test_operator_missing_interrupted_or_mismatched(self):
        for name, field, value in (
            ("-b1.end", "out", "0" * 64), ("-t1.end", "rc", 1), ("-t1.end", "rc", False),
            ("-c1.clear", "parent_birth", 23),
            ("-c1.clear", "t", [1700000026, 23500000000]),
            ("complete", "t", [1700000020, 57000000000]),
            ("-t1.clear", "ppid", 100), ("-t1.clear", "pid", 999), ("-t1.clear", "observed", 1),
            ("-t1.clear", "t", [1700000033, 33000000000]), ("-c2.end", "start", [5, 6]),
            ("series", "order", ["b1", "c1", "t2", "t1", "c2", "b2"]),
            ("complete", "incoming", 1), ("mapping", "ordinal", 1), ("go", "inv", "0" * 32),
            ("ready", "end", 1700000057),
        ):
            doc = archive(self.paths)
            doc["tags"][name][field] = value
            with self.subTest(name=name, field=field), self.assertRaises(ValueError):
                self.bound(doc)
        for key in ("complete", "clear", "-b1.end", "-b1.clear"):
            doc = archive(self.paths)
            del doc["tags"][key]
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.bound(doc)
        for field in ("-t1.stdout", "-c1.stderr", ".ctx", ".freq", ".nv"):
            doc = archive(self.paths)
            doc["files"][field]["sha"] = "0" * 64
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.bound(doc)

    def test_abort_or_inconsistent_contexts_with_valid_checksums(self):
        for field, change in (
            (".nv", lambda rows: rows.append({"abort": "revoked"})),
            (".nv", lambda rows: rows[0].__setitem__(2, 1)),
            (".freq", lambda rows: rows[0].__setitem__(2, 1)),  # NVML rc
            (".freq", lambda rows: rows[0].__setitem__(3, 0)),
            (".freq", lambda rows: rows[0].__setitem__(3, None)),
            (".freq", lambda rows: rows[0].__setitem__(1, rows[1][0])),
            (".freq", lambda rows: rows[-1].__setitem__(1, 60_000_000_000)),
            (".ctx", lambda rows: rows[1].__setitem__(1, 15_000_000_001)),
            (".ctx", lambda rows: rows.pop(2)),  # no post-exit scan
            (".ctx", lambda rows: rows[0][2].__setitem__(1, [1, 1])),
            (".ctx", lambda rows: rows[1][2].__setitem__(0, [999, 512])),
        ):
            doc = archive(self.paths)
            rows = list(map(json.loads, base64.b64decode(doc["files"][field]["data"]).splitlines()))
            change(rows)
            doc["files"][field] = lines(rows)
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.bound(doc)

    def test_clock_pair_must_fit_stage_and_stock_can_be_absent(self):
        doc = archive(self.paths)
        nv = list(map(json.loads, base64.b64decode(doc["files"][".nv"]["data"]).splitlines()))
        nv[0][2] = None  # SRBMiner stopped during measurement
        doc["files"][".nv"] = lines(nv)
        self.bound(doc)
        for key in (".nv", ".freq"):
            rows = list(map(json.loads, base64.b64decode(doc["files"][key]["data"]).splitlines()))
            for i in (0, 1):
                rows[i][0] -= 2_000_000_000
                rows[i][1] -= 2_000_000_000
            if key == ".freq":
                rows[1][1] = 15_000_000_001  # only in-stage sample ends after exit
            doc["files"][key] = lines(rows)
        with self.assertRaises(ValueError):
            self.bound(doc)

    def test_last_gap_at_stride_and_series_edges(self):
        for measured in (1, 2, 61, 62, 64, 65, 3904, 3905, 3906, 7810, 48744, 49744):
            with self.subTest(measured=measured):
                total = measured + 256
                source = timing(total)
                parsed = rates.profile(source, total, 6)
                for order in permutations(source["groups"]):
                    self.assertEqual(rates.profile(dict(source, groups=list(order)), total, 6), parsed)
                self.assertEqual(parsed["event_samples"], len(range(0, measured, 61)))
                if measured == 1:
                    self.assertIsNone(parsed["mean_gap_us"])
                else:
                    self.assertAlmostEqual(parsed["mean_gap_us"], 1.3)

    def test_group_breakdown_distinct_weighted_and_ordered(self):
        expected_keys = [(False, False), (False, True), (True, False), (True, True)]
        total = 256 + 3905  # first repeat of the joint 61 x 64 boundary
        data = timing(total)
        for i, group in enumerate(data["groups"]):
            # The fixture already varies callback and fullk by key.
            group["mean_issue_us"]["read_frame"] = 0.1 + i * 0.05
            group["mean_gap_us"] = 2.0 + i * 0.5
        original = copy.deepcopy(data["groups"])
        parsed = rates.profile(data, total, 6)
        rows = parsed["groups"]
        self.assertEqual([(r["events"], r["rollover"]) for r in rows], expected_keys)
        self.assertEqual([r["count"] for r in rows], [3780, 60, 63, 2])
        self.assertEqual([r["gap_count"] for r in rows], [3780, 60, 63, 1])
        for row, source in zip(rows, original, strict=True):
            self.assertEqual(row, {k: v for k, v in source.items() if k != "hit"})

        event_rows = [r for r in original if r["events"]]
        # Weighted checks use each interval family independently, not a sum of
        # the nested host/issue spans.
        n = parsed["measured"]
        for field in ("mean_host_us", "mean_issue_us"):
            for name in parsed[field]:
                weighted = math.fsum(r["count"] * r[field][name] for r in original) / n
                self.assertAlmostEqual(parsed[field][name], weighted, places=7)
        for name in parsed["mean_stream_us"]:
            weighted = math.fsum(
                r["count"] * r["mean_stream_us"][name] for r in event_rows
            ) / parsed["event_samples"]
            self.assertAlmostEqual(parsed["mean_stream_us"][name], weighted, places=7)
        weighted_gap = math.fsum(
            r["gap_count"] * r["mean_gap_us"] for r in original if r["gap_count"]
        ) / (n - 1)
        self.assertAlmostEqual(parsed["mean_gap_us"], weighted_gap, places=7)
        data["groups"].reverse()
        self.assertEqual(parsed, rates.profile(data, total, 6))

    def test_rollover_effect_frequency_sign_weights_and_order(self):
        total = 256 + 3905
        data = with_host_effects(
            total, {False: 100.0, True: 200.0}, {False: 10.0, True: -10.0})
        parsed = rates.profile(data, total, 1000)
        effect = parsed["rollover_host_effect"]
        self.assertEqual([row["events"] for row in effect], [False, True])
        self.assertEqual([row["rollover_false_count"] for row in effect], [3780, 63])
        self.assertEqual([row["rollover_true_count"] for row in effect], [60, 2])
        shifts = dict(wait=10, claim_reserve=20, prepare=30, admission=40,
                      callback=50, postcheck=60, finish=70)
        for row, sign, count in zip(effect, (1, -1), (60, 2), strict=True):
            host_names = set(shifts)
            delta = row["delta_mean_host_us"]
            contribution = row["contribution_us_per_measured_attempt"]
            self.assertEqual(set(delta), host_names)
            self.assertEqual(set(contribution), host_names)
            self.assertNotIn("read_frame", delta)
            self.assertNotIn("fullk", delta)
            for name, shift in shifts.items():
                self.assertEqual(delta[name], sign * shift)
                self.assertAlmostEqual(contribution[name], sign * shift * count / 3905)
        reversed_data = copy.deepcopy(data)
        reversed_data["groups"].reverse()
        self.assertEqual(parsed, rates.profile(reversed_data, total, 1000))

    def test_rollover_effect_same_means_absent_pair_and_single_attempt(self):
        total = 256 + 3905
        same = rates.profile(
            with_host_effects(total, {False: 100.0, True: 200.0}, {False: 0.0, True: 0.0}),
            total, 1000)["rollover_host_effect"]
        for row in same:
            for value in row["delta_mean_host_us"].values():
                self.assertEqual(value, 0.0)
            for value in row["contribution_us_per_measured_attempt"].values():
                self.assertEqual(value, 0.0)

        missing_total = 256 + 64
        missing = rates.profile(timing(missing_total), missing_total, 1000)
        missing_by_events = {row["events"]: row for row in missing["rollover_host_effect"]}
        no_pair = missing_by_events[False]
        present = missing_by_events[True]
        self.assertEqual((no_pair["rollover_false_count"], no_pair["rollover_true_count"]),
                         (62, 0))
        self.assertTrue(all(v is None for v in no_pair["delta_mean_host_us"].values()))
        self.assertTrue(all(v is None for v in no_pair["contribution_us_per_measured_attempt"].values()))
        self.assertEqual((present["rollover_false_count"], present["rollover_true_count"]),
                         (1, 1))
        self.assertTrue(all(v is not None for v in present["delta_mean_host_us"].values()))
        self.assertTrue(all(v is not None for v in present["contribution_us_per_measured_attempt"].values()))

        single_total = 256 + 1
        single = rates.profile(timing(single_total), single_total, 1000)
        for row in single["rollover_host_effect"]:
            self.assertTrue(all(v is None for v in row["delta_mean_host_us"].values()))
            self.assertTrue(all(v is None for v in row["contribution_us_per_measured_attempt"].values()))
        self.assertEqual(single["rollover_host_effect"][0]["rollover_false_count"], 0)
        self.assertEqual(single["rollover_host_effect"][0]["rollover_true_count"], 0)
        self.assertEqual(single["rollover_host_effect"][1]["rollover_false_count"], 0)
        self.assertEqual(single["rollover_host_effect"][1]["rollover_true_count"], 1)

    def test_absent_groups_and_single_attempt(self):
        expected_keys = [(False, False), (False, True), (True, False), (True, True)]
        small_total = 256 + 1
        small = rates.profile(timing(small_total), small_total, 6)
        small_rows = small["groups"]
        self.assertEqual([(r["events"], r["rollover"]) for r in small_rows], expected_keys)
        absent = [r for r in small_rows if not r["count"]]
        self.assertEqual(len(absent), 3)
        for row in absent:
            self.assertEqual(row["gap_count"], 0)
            for field in ("mean_host_us", "mean_issue_us", "mean_stream_us", "mean_gap_us"):
                self.assertIsNone(row[field])
        self.assertEqual(small_rows[-1]["count"], 1)
        self.assertEqual(small_rows[-1]["gap_count"], 0)
        self.assertIsNone(small_rows[-1]["mean_gap_us"])
        self.assertIsNotNone(small_rows[-1]["mean_stream_us"])
        self.assertIsNone(small["mean_gap_us"])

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
