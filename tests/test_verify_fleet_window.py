"""Synthetic captures with a fake subprocess. No proof validity claims."""
import base64
import json
from pathlib import Path
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import verify_fleet_window as fleet
from fleet_qualification import _check_progress


if __package__:
    from .fleet_proof_fixture import fake_proof
else:
    from fleet_proof_fixture import fake_proof


def proof(n):
    return fake_proof(n, 1024, 2048)


def native_totals(counters):
    return ("Сеанс завершён. Заданий {}, попыток {}, тайлов {}, найдено {}, "
            "отправлено {}, принято {}, отклонено {}, устарело {}, без ответа {}."
            .format(*counters))


class VerificationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        workers = {}
        for d, stamps, samples in (
                (0, [90, 100, 150, 180, 210], [(50, 0), (100, 1), (150, 2), (180, 2), (210, 2)]),
                (1, [170], [(100, 0), (130, 0), (150, 0), (200, 1), (210, 1)])):
            folder = self.root / str(d)
            folder.mkdir()
            events = []
            for i, t in enumerate(stamps, 1):
                name = f"proof-{i}.b64"
                events.append((t, name))
                (folder / name).write_bytes(proof(d * 10 + i))
            (folder / "output").write_text("".join(f"NPROG1 {t} {tiles} 500\n" for t, tiles in samples))
            counters = [1, 10, 10 * 8 * 2048] + [len(events)] * 3 + [0] * 3
            workers[str(d)] = dict(exit=0, error=None, receipts=events, counters=counters)
        batch = [dict(first_ns=100, last_ns=180, ok=True), dict(first_ns=130, last_ns=210, ok=True)]
        result = dict(finished=True, pool_acceptance_checked=False, workers=workers, devices=[0, 1],
                      cols=2048, calls=[dict(index=6, controlled=True, batch=batch)])
        (self.root / "result.json").write_text(json.dumps(result))
        self.seen = []
        self.shape = (1024, 2048)
        self.nbits = "0x1b400000"
        self.runner = self.enterContext(patch.object(fleet.subprocess, "run", side_effect=self.reference))

    def reference(self, cmd, cwd, **_):
        args = dict(zip(cmd[1::2], cmd[2::2]))
        self.assertEqual(args["--header-hex"], bytes((11 + 7 * i) % 256 for i in range(76)).hex())
        self.assertEqual(args["--cert-version"], "3")
        self.assertEqual(args["--nbits"], self.nbits)
        raw = base64.b64decode((cwd / args["--proof-base64-file"]).read_bytes(), validate=True)
        self.assertEqual(struct.unpack_from("<5Q", raw), (*self.shape, 4096, 128, 32))
        self.seen.append(raw[40 + 32 * 1032 + 8 + 32 * 8 + 8])
        answer = dict(verified=True, verifier="official_pearl_verify_plain_proof", stage="verified",
                      upstream_commit=fleet.REFERENCE, cert_version=3, nbits=self.nbits, proof_bytes=len(raw))
        if self.seen[-1] == 99:
            answer["nbits"] = "0x1e080000"
        return SimpleNamespace(returncode=0, stdout=json.dumps(answer).encode())

    def test_stock_job_pins_reference_and_never_qualifies(self):
        path = self.root / "result.json"
        report = json.loads(path.read_bytes())
        with self.assertRaisesRegex(ValueError, "mode mismatch"):
            fleet.verify_window(self.root, __file__, stock_difficulty=True)
        self.nbits = "0x1a080000"
        n = int(self.nbits, 16)
        self.assertEqual((n & 0x7fffff) << (8 * ((n >> 24) - 3)), 1 << 203)
        job = dict(job_id="bench-203", target=f"{1 << 203:064x}", nbits=self.nbits)
        report.update(stock_job=job, calls=[], devices=list(range(4)), synthetic_arrivals=True)
        for key in ("2", "3"):
            (self.root / key).mkdir()
            report["workers"][key] = dict(exit=0, error=None, receipts=[], counters=[1, 1, 16384] + [0]*6)
        for key in report["workers"]:
            (self.root / key / "stock-job.json").write_text(json.dumps(job))
        path.write_text(json.dumps(dict(report, stock_job=dict(job, nbits=fleet.NBITS))))
        with self.assertRaisesRegex(ValueError, "expected synthetic"):
            fleet.verify_window(self.root, __file__, stock_difficulty=True)
        self.runner.assert_not_called()
        path.write_text(json.dumps(report))
        result = fleet.verify_window(self.root, __file__, stock_difficulty=True)
        self.assertTrue(result["ok"])
        self.assertFalse(result["qualified"])
        self.assertEqual(result["verified"], 6)
        (self.root / "1/proof-1.b64").write_bytes(proof(99))
        self.assertFalse(fleet.verify_window(self.root, __file__, stock_difficulty=True)["ok"])

    def test_compact_requires_real_shape_and_correct_tile_count(self):
        path = self.root / "result.json"
        report = json.loads(path.read_bytes())
        report.update(panel_mode="compact", rows=1536, cols=5120, K=4096, tile_rows=8, tile_cols=16)
        self.shape = (1536, 5120)
        for key, worker in report["workers"].items():
            worker["counters"][2] = 61440 * worker["counters"][1]
            for i, (_, name) in enumerate(worker["receipts"], 1):
                (self.root / key / name).write_bytes(fake_proof(int(key)*10+i, *self.shape))
        path.write_text(json.dumps(report))
        result = fleet.verify_window(self.root, __file__)
        self.assertTrue(result["ok"])
        self.assertEqual(result["panel_mode"], "compact")
        for key in ("rows", "cols", "K", "tile_rows", "tile_cols"):
            self.assertEqual(result[key], report[key])
        (self.root / "0/proof-2.b64").write_bytes(fake_proof(2, *self.shape, b_count=15))
        self.assertFalse(fleet.verify_window(self.root, __file__)["ok"])
        report["workers"]["0"]["counters"][2] = 10 * 8 * 5120
        path.write_text(json.dumps(report))
        with self.assertRaisesRegex(ValueError, "worker result"):
            fleet.verify_window(self.root, __file__)

    def test_reject_partial_or_conflicting_geometry(self):
        path = self.root / "result.json"
        report = json.loads(path.read_bytes())
        shape = dict(panel_mode="rect2048", rows=1024, cols=2048, K=4096, tile_rows=8, tile_cols=16)
        for change in (dict(rows=1024), dict(cols=5120), dict(cols=8192), dict(shape, K=4096.0),
                       dict(shape, panel_mode="square"), dict(shape, tile_rows=16, tile_cols=8)):
            path.write_text(json.dumps(dict(report, **change)))
            with self.subTest(change=change), self.assertRaises(ValueError):
                fleet.verify_window(self.root, __file__)
        self.runner.assert_not_called()

    def test_all_proofs_and_batch_intersections(self):
        result = fleet.verify_window(self.root, __file__)
        self.assertTrue(result["ok"])
        self.assertEqual(self.seen, [1, 2, 3, 4, 5, 11])
        self.assertEqual(result["verified"], 6)
        self.assertEqual(result["per_device"]["0"]["verified"], 5)
        first, second = result["calls"][0]["batch"]
        self.assertEqual((first["verified"], second["verified"]), (4, 4))
        self.assertEqual((first["with_progress"], second["with_progress"]), (2, 1))
        self.assertEqual(first["per_device"]["1"]["with_progress"], 0)
        self.assertEqual(second["per_device"]["1"]["with_progress"], 1)

    def test_duplicate_and_wrong_target_fail_without_skipping_remaining_files(self):
        (self.root / "0/proof-2.b64").write_bytes(proof(99))
        (self.root / "1/proof-1.b64").write_bytes(proof(1))
        result = fleet.verify_window(self.root, __file__)
        self.assertEqual(len(self.seen), 6)
        self.assertFalse(result["ok"])
        self.assertEqual(result["duplicate_roots"], 1)
        self.assertEqual(result["verified"], 5)

    def test_missing_progress_is_unknown_and_orphans_rejected(self):
        (self.root / "1/output").unlink()
        result = fleet.verify_window(self.root, __file__)
        self.assertTrue(result["ok"])
        self.assertIsNone(result["calls"][0]["batch"][0]["with_progress"])
        (self.root / "0/proof-6.b64").write_bytes(proof(6))
        with self.assertRaises(ValueError):
            fleet.verify_window(self.root, __file__)

    def decode_trial(self, fault="healthy", *, renewals=(), samples=None):
        """One verified proof. Only the two-stream batch has decode headroom."""
        root = self.root / fault
        root.mkdir()
        ms = 1_000_000
        devices = [0, 1, 2, 3]
        idle_only = fault.startswith("idle-only")
        data = dict(devices=devices, workers={}, calls=[], drains=[], frames=[], cols=2048,
                    finished=True, measurement_valid=True, drain_events=True, decode=not idle_only,
                    first_token_events=fault != "no-feedback", pool_acceptance_checked=False,
                    inference_errors=dict(errors=0, oom=0, preemptions=0))
        logs = [[] for _ in devices]
        previous = [0] * 4
        tiles = [0] * 4

        def publish(reason, at, duty):
            sequences = {str(d): 100 * d + len(data["frames"]) + 1 for d in devices}
            data["frames"].append(dict(reason=reason, duty=[duty] * 4, sequences=sequences,
                                       start_ns=at, end_ns=at + ms))
            return sequences

        for i in range(8):
            t = (i + 1) * 1000 * ms
            active = 4 <= i <= 6
            batch = []
            for start in ([10, 20] if i in (3, 6) else [10]):
                first, last = t + start * ms, t + 250 * ms
                batch.append(dict(ok=True, epoch=i, request_in_ns=t, start_ns=t + 5 * ms, first_ns=first,
                                  last_ns=last, done_ns=t + 260 * ms, completion_tokens=5, chunks=3,
                                  chunk_ns=[first, t + 100 * ms, last], server_itl_ms=[3, 4, 5, 6]))
            data["calls"].append(dict(index=i, controlled=active, batch=batch))
            if not active:
                continue
            grant = i == 6 and fault != "idle" and not idle_only
            req = publish("request", t + ms, 0)
            if grant:
                probe = publish("decode", t + 30 * ms, 45)
                for start, end, duty in renewals:
                    publish("decode", t + start * ms, 45)
                    data["frames"][-1].update(end_ns=t + end * ms, duty=[duty, 31, 45, 45])
                if fault == "early-full":
                    publish("decode", t + 245 * ms, 45)
                    renewal = data["frames"][-1]
                hold = publish("drain", t + (130 if fault == "hold" else 261) * ms, 0)
            idle = publish("idle", t + 650 * ms, 1000)
            for d in devices:
                key = str(d)
                old = previous[d]
                logs[d].append(f"NDRAIN1 {req[key]} {t+3*ms} {old} {old} {old} {t+4*ms}")
                if grant:
                    logs[d].append(f"NRESUME1 {probe[key]} {t+37*ms} {t+35*ms} {old}")
                for tick in (6, 10, 20, 40, 100, 160, 220, 250):
                    if tick == 6 and fault == "idle-only-arrival-gap":
                        continue
                    if tick == 6 and fault == "idle-only-arrival-one-card" and d == 2 and i == 6:
                        continue
                    if fault == "partial" and d == 3 and i == 6 and tick > 40:
                        continue
                    working = grant and tick >= 40 and (fault != "hold" or tick < 130)
                    if working and not (d == 0 and fault == "other-device"):
                        tiles[d] += 16384
                    duty = 45 if working else 0
                    if working and d == 0 and samples:
                        duty = samples.get(tick, duty)
                    if fault == "probe-before-grant" and d == 3 and i == 6 and tick == 10:
                        duty = 45
                    if idle_only and i == 6 and d == 3:
                        if fault == "idle-only-missing":
                            continue
                        if fault in ("idle-only-busy", "idle-only-duty") and tick >= 100:
                            duty = 1000
                        if fault in ("idle-only-busy", "idle-only-growth") and tick == 100:
                            tiles[d] += 16384
                    if d == 0 and fault == "zero-duty":
                        duty = 0
                    extra = int(working and d == 0 and fault == "bad-tiles" and tick == 100)
                    logs[d].append(f"NPROG1 {t+tick*ms} {tiles[d]+extra} {duty}")
                if grant:
                    last = t + (120 if fault == "hold" else 255) * ms
                    ack = t + (135 if fault == "hold" else 265) * ms
                    logs[d].append(f"NDRAIN1 {hold[key]} {ack-ms} {last} {last} {last} {ack}")
                    old = last
                    if fault == "busy-after-decode" and d == 3:
                        logs[d].append(f"NPROG1 {t+400*ms} {tiles[d]} 1000")
                previous[d] = t + 655 * ms
                logs[d].append(f"NRESUME1 {idle[key]} {previous[d]} {t+652*ms} {old}")
                tiles[d] += 16384
            data["drains"].append(dict(epoch=i, sequences=req, workers=[], request_in_ns=t,
                                       request_end_ns=t + 270 * ms, publish_start_ns=t + ms,
                                       inhibit_published_ns=t + 2 * ms))
        stamp = {"idle": 6800, "delayed": 7022, "last": 7250, "straddles": 7230,
                 "hold": 7120}.get(fault, 7100) * ms
        for d in devices:
            path = root / str(d)
            path.mkdir()
            events = []
            if d == 0:
                events.append([stamp, "proof-1.b64"])
                (path / "proof-1.b64").write_bytes(proof(1))
            counters = [1, tiles[d] // 16384, tiles[d]] + [len(events)] * 3 + [0] * 3
            final = native_totals(counters)
            (path / "output").write_text("\n".join(logs[d] + [final]) + "\n", encoding="utf-8")
            data["workers"][str(d)] = dict(exit=0, error=None, pid=100 + d,
                                           counters=counters, receipts=events)
        data["drains"] = fleet.read_drains(root, data)
        if fault == "idle-only-impossible-itl":
            # A slower apparent baseline must not excuse 4 seconds in a 255 ms request.
            data["calls"][1]["batch"][0]["server_itl_ms"] = [1000] * 4
        if fault in ("idle-only-limit", "idle-only-early"):
            # Change the manifest and summary together so a stale summary
            # alone cannot account for rejection of the early grant.
            event = data["drains"][-1]
            start = event["request_end_ns"] + 350 * ms - int(fault == "idle-only-early")
            data["frames"][-1].update(start_ns=start, end_ns=start + ms)
            for ack in event["workers"]:
                ack.update(resume_grant_ns=start, resume_publish_end_ns=start + ms)
        if fault == "early-full":
            # Keep the original drain summaries. Only the replay sees a full grant
            # after the final payload (+250 ms) but before stream completion (+260 ms).
            start = data["drains"][-1]["request_in_ns"] + 251 * ms
            renewal.update(reason="idle", duty=[1000] * 4, start_ns=start, end_ns=start + ms)
        (root / "result.json").write_text(json.dumps(data))
        limits = fleet.Limits(4, 8, 3, 5, 1.05, 1.07, .97, "server_itl_ms")
        return fleet.verify_window(root, __file__, limits=limits)

    def test_second_drain_after_decode_requires_fresh_admit(self):
        self.assertTrue(self.decode_trial()["qualified"])
        root = self.root / "healthy"
        output = root / "3" / "output"
        original = output.read_text(encoding="utf-8").splitlines()
        data = json.loads((root / "result.json").read_text())
        entry = data["drains"][-1]["request_in_ns"]
        hold = next(f for f in data["frames"] if f["reason"] == "drain")
        seq = hold["sequences"]["3"]
        target = next(i for i, line in enumerate(original) if line.startswith(f"NDRAIN1 {seq} "))
        resume = next(i for i in range(target + 1, len(original)) if original[i].startswith("NRESUME1 "))
        limits = fleet.Limits(4, 8, 3, 5, 1.05, 1.07, .97, "server_itl_ms")

        # The first decode attempt runs from +35 to +37 ms. Only change
        # the worker log. The second hold is absent from the request summary.
        for admitted, submitted, done, valid in (
                (36, 255, 255, False), (37, 255, 255, True),
                (35, 36, 37, True), (37, 37, 37, True),
                (34, 36, 37, False), (36, 36, 37, False)):
            with self.subTest(admitted=admitted, submitted=submitted, done=done):
                lines = original.copy()
                fields = lines[target].split()
                fields[3:6] = [str(entry + t * 1_000_000) for t in (admitted, submitted, done)]
                lines[target] = " ".join(fields)
                following = lines[resume].split()
                following[4] = fields[5]
                lines[resume] = " ".join(following)
                output.write_text("\n".join(lines) + "\n", encoding="utf-8")
                result = fleet.verify_window(root, __file__, limits=limits)
                self.assertTrue(result["proof_ok"])
                self.assertEqual(result["drain_ok"], valid)
                self.assertEqual(result["qualified"], valid)

    def test_decode_without_completed_work_still_requires_a_second_hold_ack(self):
        self.assertTrue(self.decode_trial()["qualified"])
        root = self.root / "healthy"
        path = root / "3" / "output"
        data = json.loads((root / "result.json").read_text())
        records = path.read_text(encoding="utf-8").splitlines()
        first = data["drains"][-1]["sequences"]["3"]
        request, probe, hold, idle = [i for i, row in enumerate(records)
                                      if row.startswith(("NDRAIN1 ", "NRESUME1 "))
                                      and int(row.split()[1]) >= first]
        # The worker applied no decode attempt. A later idle resume
        # still points to the same previous completion as the request.
        old = records[request].split()[3:6]
        fields = records[hold].split()
        fields[3:6] = old
        records[hold] = " ".join(fields)
        fields = records[idle].split()
        fields[4] = old[2]
        records[idle] = " ".join(fields)
        records[probe] = ""
        path.write_text("\n".join(records) + "\n", encoding="utf-8")
        rebuilt = fleet.read_drains(root, data)
        self.assertEqual(len(rebuilt[-1]["workers"]), 4)
        records[hold] = ""
        path.write_text("\n".join(records) + "\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            fleet.read_drains(root, data)

    def test_decode_overlap_requires_published_duty_on_both_edges(self):
        self.assertTrue(self.decode_trial()["qualified"])
        root = self.root / "healthy"
        output = root / "0" / "output"
        lines = output.read_text(encoding="utf-8").splitlines()
        entry = json.loads((root / "result.json").read_text())["drains"][-1]["request_in_ns"]
        limits = fleet.Limits(4, 8, 3, 5, 1.05, 1.07, .97, "server_itl_ms")
        # Change only one raw sample after the summary is complete.
        for tick in (100, 160):
            with self.subTest(tick=tick):
                stamp = entry + tick * 1_000_000
                target = next(i for i, line in enumerate(lines) if line.startswith(f"NPROG1 {stamp} "))
                changed = lines.copy()
                fields = changed[target].split()
                self.assertEqual(fields[3], "45")
                fields[3] = "999"
                changed[target] = " ".join(fields)
                output.write_text("\n".join(changed) + "\n", encoding="utf-8")
                result = fleet.verify_window(root, __file__, limits=limits)
                self.assertTrue(result["proof_ok"] and result["drain_ok"])
                self.assertFalse(result["decode_overlap_ok"] or result["qualified"])
                self.assertEqual(result["decode_overlap"]["verified_with_progress"], 0)

    def test_decode_renewals_follow_observed_order_on_each_device(self):
        # The receipt is at +100 ms, in the bracket [+100, +160).
        for name, renewals, samples, valid in (
                ("slow-renewal", [(98, 99, 30)], {160: 30, 220: 30}, True),
                ("in-flight", [(90, 170, 30)], {160: 30, 220: 30}, True),
                ("reissued", [(90, 91, 30), (150, 151, 45)], {100: 30}, True),
                ("skipped", [(80, 81, 30), (98, 99, 20)], {160: 20, 220: 20}, True),
                ("future", [(110, 111, 30)], {100: 30, 160: 30}, False),
                ("wrong-card", [(90, 91, 30)], {100: 31, 160: 31}, False),
                ("paused-after-resume", [], {40: 0}, False),
                ("reverse", [(90, 170, 30)], {100: 30, 220: 30}, False),
                ("before-receipt", [(38, 170, 30)], {40: 30, 220: 30}, False)):
            with self.subTest(name=name):
                result = self.decode_trial(name, renewals=renewals, samples=samples)
                self.assertTrue(result["proof_ok"] and result["drain_ok"])
                self.assertEqual(result["decode_overlap"]["verified_with_progress"], int(valid))
                self.assertEqual(result["decode_overlap_ok"], valid)
                self.assertEqual(result["qualified"], valid)

    def test_arrival_needs_samples_between_start_and_latest_first_token(self):
        positive = self.decode_trial("idle-only")
        self.assertTrue(positive["qualified"])
        gap = self.decode_trial("idle-only-arrival-gap")
        self.assertTrue(gap["proof_ok"] and gap["drain_ok"])
        self.assertFalse(gap["measurement_valid"] or gap["qualified"])
        one_card = self.decode_trial("idle-only-arrival-one-card")
        self.assertTrue(one_card["proof_ok"] and one_card["drain_ok"])
        self.assertFalse(one_card["measurement_valid"] or one_card["qualified"])

    def test_arrival_excludes_dispatch_and_requires_three_quarters_coverage(self):
        self.assertTrue(self.decode_trial("healthy")["qualified"])
        root = self.root / "healthy"
        output = root / "0" / "output"
        data = json.loads((root / "result.json").read_text())
        request = data["calls"][4]["batch"][0]
        start, end = request["start_ns"], request["first_ns"]
        cutoff = start + (end - start) // 4
        original = output.read_text(encoding="utf-8").splitlines()
        limits = fleet.Limits(4, 8, 3, 5, 1.05, 1.07, .97, "server_itl_ms")
        target = next(i for i, line in enumerate(original)
                      if line.startswith(f"NPROG1 {start + 1_000_000} "))
        for stamp, valid in ((start, False), (start + 1, True), (cutoff, True), (cutoff + 1, False)):
            with self.subTest(stamp=stamp):
                lines = original.copy()
                fields = lines[target].split()
                fields[1] = str(stamp)
                lines[target] = " ".join(fields)
                output.write_text("\n".join(lines) + "\n", encoding="utf-8")
                result = fleet.verify_window(root, __file__, limits=limits)
                self.assertTrue(result["proof_ok"] and result["drain_ok"])
                self.assertEqual(result["measurement_valid"], valid)
                self.assertEqual(result["qualified"], valid)

    def test_arrival_uses_earliest_start_and_latest_first_token_in_pair(self):
        self.assertTrue(self.decode_trial("idle-only")["qualified"])
        root = self.root / "idle-only"
        data = json.loads((root / "result.json").read_text())
        firsts = [row["first_ns"] for row in data["calls"][6]["batch"]]
        self.assertEqual(len(firsts), 2)
        self.assertLess(firsts[0], firsts[1])
        # Only the earlier dispatch precedes the first progress sample.
        data["calls"][6]["batch"][1]["start_ns"] += 2_000_000
        (root / "result.json").write_text(json.dumps(data), encoding="utf-8")
        output = root / "0" / "output"
        lines = output.read_text(encoding="utf-8").splitlines()
        target = next(i for i, line in enumerate(lines)
                      if line.startswith(f"NPROG1 {firsts[0]} "))
        lines.pop(target)
        output.write_text("\n".join(lines) + "\n", encoding="utf-8")
        result = fleet.verify_window(
            root, __file__, limits=fleet.Limits(4, 8, 3, 5, 1.05, 1.07, .97, "server_itl_ms"))
        self.assertTrue(result["proof_ok"] and result["drain_ok"]
                        and result["measurement_valid"] and result["qualified"])

    def test_tp4_native_totals_must_be_one_complete_line(self):
        self.assertTrue(self.decode_trial()["qualified"])
        root = self.root / "healthy"
        output = root / "3" / "output"
        original = output.read_text(encoding="utf-8").splitlines()
        final = original[-1]
        self.assertIn("попыток 8, тайлов 131072", final)
        limits = fleet.Limits(4, 8, 3, 5, 1.05, 1.07, .97, "server_itl_ms")
        variants = {
            "missing": original[:-1],
            "ahead": original[:-1] + [native_totals([1, 9, 147456, 0, 0, 0, 0, 0, 0])],
            "indented-duplicate": original[:-1] + [" " + final, final],
            "trailing-data": original + ["unexpected output"],
            "leading-zero": original[:-1] + [final.replace("попыток 8", "попыток 08", 1)],
            "duplicate": original + [final],
            "corrupt": original[:-1] + [final.replace("попыток 8", "попыток eight", 1)],
            "negative": original[:-1] + [final.replace("попыток 8", "попыток -8", 1)],
            "jobs": original[:-1] + [final.replace("Заданий 1", "Заданий 2", 1)],
            "attempts": original[:-1] + [final.replace("попыток 8", "попыток 9", 1)],
            "tiles": original[:-1] + [final.replace("тайлов 131072", "тайлов 131073", 1)],
            "found": original[:-1] + [final.replace("найдено 0", "найдено 1", 1)],
            "submits": original[:-1] + [final.replace("отправлено 0", "отправлено 1", 1)],
            "accepted": original[:-1] + [final.replace("принято 0", "принято 1", 1)],
            "rejected": original[:-1] + [final.replace("отклонено 0", "отклонено 1", 1)],
            "stale": original[:-1] + [final.replace("устарело 0", "устарело 1", 1)],
            "unknown": original[:-1] + [final.replace("без ответа 0", "без ответа 1", 1)],
        }
        for name, lines in variants.items():
            with self.subTest(kind=name):
                output.write_text("\n".join(lines) + "\n", encoding="utf-8")
                result = fleet.verify_window(root, __file__, limits=limits)
                self.assertTrue(result["proof_ok"] and result["drain_ok"])
                self.assertFalse(result["measurement_valid"] or result["qualified"])

    def test_native_totals_line_endings_and_unrelated_log_bytes(self):
        self.assertTrue(self.decode_trial()["qualified"])
        root = self.root / "healthy"
        output = root / "0" / "output"
        raw = output.read_bytes().replace(b"\r\n", b"\n")
        limits = fleet.Limits(4, 8, 3, 5, 1.05, 1.07, .97, "server_itl_ms")
        for name, content, valid in (
                ("crlf", raw.replace(b"\n", b"\r\n"), True),
                ("other-output", b"diagnostic: \xff\n" + raw, True),
                ("truncated", raw[:-1], False),
                ("bare-cr", raw[:-1] + b"\r", False),
                ("bad-total", raw[:-2] + b"\xff.\n", False)):
            with self.subTest(name=name):
                output.write_bytes(content)
                result = fleet.verify_window(root, __file__, limits=limits)
                self.assertTrue(result["proof_ok"] and result["drain_ok"])
                self.assertEqual(result["measurement_valid"], valid)
                self.assertEqual(result["qualified"], valid)

    def test_tp4_decode_intersection_credited_only_once(self):
        result = self.decode_trial()
        self.assertTrue(result["qualified"] and result["decode_overlap_ok"])
        # Reporting the same receipt to both clients cannot make two proofs.
        self.assertEqual([x["verified"] for x in result["calls"][6]["batch"]], [1, 1])
        overlap = result["decode_overlap"]
        self.assertEqual(overlap["payload_ns"], 720_000_000)
        self.assertEqual(overlap["verified_with_progress"], 1)
        self.assertEqual(overlap["per_device"]["0"]["sampled_attempts"], 3)
        self.assertFalse(overlap["proof_attempt_linked"])

    def test_idle_only_qualification_has_no_decode_claim(self):
        result = self.decode_trial("idle-only")
        self.assertTrue(result["qualified"])
        self.assertFalse(result["decode"])
        self.assertIsNone(result["decode_overlap_ok"])
        self.assertIsNone(result["decode_overlap"])

    def test_worker_receipts_are_bounded_by_attempts_on_each_card(self):
        self.assertTrue(self.decode_trial("idle-only")["qualified"])
        root = self.root / "idle-only"
        path = root / "result.json"
        data = json.loads(path.read_text())
        limits = fleet.Limits(4, 8, 3, 5, 1.05, 1.07, .97, "server_itl_ms")

        worker = data["workers"]["3"]
        completions = [next(w["idle_first_done_ns"] for w in evt["workers"] if w["device"] == 3)
                       for evt in data["drains"]]
        self.assertEqual(len(completions), worker["counters"][1])

        def verify(count):
            events = []
            for i in range(1, count + 1):
                name = f"proof-{i}.b64"
                (root / "3" / name).write_bytes(proof(i + 1))
                done = completions[min(i, len(completions)) - 1]
                events.append([done + i * 1_000_000, name])
            worker["receipts"] = events
            worker["counters"][3:6] = [count] * 3
            # Keep both sources consistent so only the attempt bound can fail.
            output = root / "3" / "output"
            lines = output.read_text(encoding="utf-8").splitlines()
            lines[-1] = native_totals(worker["counters"])
            output.write_text("\n".join(lines) + "\n", encoding="utf-8")
            path.write_text(json.dumps(data))
            return fleet.verify_window(root, __file__, limits=limits)

        valid = verify(3)
        self.assertTrue(valid["proof_ok"] and valid["drain_ok"]
                        and valid["measurement_valid"] and valid["qualified"])
        excess = verify(4)
        self.assertTrue(excess["proof_ok"] and excess["drain_ok"])
        self.assertEqual(excess["per_device"]["3"]["verified"], 4)
        self.assertLess(excess["verified"], sum(w["counters"][1] for w in data["workers"].values()))
        self.assertFalse(excess["measurement_valid"] or excess["qualified"])

    def test_timing_uses_raw_worker_hits_and_rebuilt_drains(self):
        baseline = self.decode_trial("idle-only")
        self.assertTrue(baseline["qualified"])
        root = self.root / "idle-only"
        path = root / "result.json"
        data = json.loads(path.read_text())
        data.update(attempt_timing=True, hit_timing={"forged": True}, timing_ok=True)
        path.write_text(json.dumps(data))
        limits = fleet.Limits(4, 8, 3, 5, 1.05, 1.07, .97, "server_itl_ms")
        output = root / "0" / "output"
        lines = output.read_bytes().splitlines(keepends=True)
        done = data["drains"][-1]["workers"][0]["last_done_ns"]
        self.assertGreater(done, 0)
        hit = b"NHIT1 " + b" ".join(str(done + i).encode() for i in range(7)) + b"\n"

        def replay(records):
            output.write_bytes(b"".join(lines[:-1]) + records + lines[-1])
            return fleet.verify_window(root, __file__, limits=limits)

        result = replay(hit)
        self.assertTrue(result.pop("timing_ok"))
        timing = result.pop("hit_timing")
        self.assertEqual(result, baseline)
        self.assertEqual(timing["all"]["ties"], 3)
        self.assertEqual(timing["all"]["window_ns"], 0)
        last = timing["epochs"][-1]
        self.assertEqual(last["pids"], [100, 101, 102, 103])
        self.assertEqual([m["pid"] for m in last["matches"]], [100])
        self.assertEqual(last["matches"][0]["done_ns"], done)
        self.assertEqual(last["matches"][0]["hit_index"], 0)
        self.assertIs(last["matches"][0]["first_hit"], True)
        self.assertEqual(timing["all"]["first_hit_epochs"], 0)
        self.assertEqual(timing["all"]["later_hit_epochs"], 0)
        profiles = timing["by_device"]
        self.assertEqual({d: p["count"] for d, p in profiles.items()},
                         {"0": 1, "1": 0, "2": 0, "3": 0})
        self.assertEqual(profiles["0"]["first_stage_ns"], dict.fromkeys(timing["stages"], 1))
        self.assertIsNone(profiles["0"]["later_p50_ns"])
        self.assertIsNone(profiles["1"]["first_stage_ns"])
        for bad in (b"", hit * 2, b"NHIT1 OVERFLOW\n", hit.replace(b"NHIT1", b"NHIT2")):
            with self.subTest(bad=bad):
                self.assertEqual(replay(bad), dict(baseline, timing_ok=False))

        # A late ACK on the only matching worker breaks the tie. The hit
        # ended before entry, leaving the full window unattributed.
        event = data["drains"][-1]
        seq = event["sequences"]["0"]
        row = next(i for i, line in enumerate(lines) if line.startswith(f"NDRAIN1 {seq} ".encode()))
        ack = event["request_in_ns"] + 5_000_001
        lines[row] = lines[row].rsplit(b" ", 1)[0] + f" {ack}\n".encode()
        event["workers"][0]["drained_ack_ns"] = ack
        path.write_text(json.dumps(data))
        slow = replay(hit)
        self.assertTrue(slow["timing_ok"] and slow["proof_ok"])
        self.assertFalse(slow["drain_ok"] or slow["qualified"])
        group = slow["hit_timing"]["slow"]
        self.assertEqual(slow["hit_timing"]["by_device"], profiles)
        self.assertEqual((group["epochs"], group["matched"], group["ties"]), (1, 1, 0))
        self.assertEqual((group["first_hit_epochs"], group["later_hit_epochs"]), (1, 0))
        self.assertEqual(group["window_ns"], group["uncovered_ns"])
        self.assertGreater(group["uncovered_ns"], 0)

        # A saved summary cannot stand in for a failed raw replay.
        data["drains"][1]["workers"][0]["pid"] += 1
        path.write_text(json.dumps(data))
        broken = replay(hit)
        self.assertTrue(broken["proof_ok"])
        self.assertFalse(broken["timing_ok"] or broken["drain_ok"])
        self.assertNotIn("hit_timing", broken)

    def test_tp4_receipts_stay_between_baseline_and_postcheck(self):
        self.assertTrue(self.decode_trial("idle-only")["qualified"])
        root = self.root / "idle-only"
        path = root / "result.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        # Either client can finish last. The earlier completion cannot
        # establish the lower bound for worker startup.
        pair = data["calls"][3]["batch"]
        pair[0]["done_ns"] += 1_000_000
        lower = max(row["done_ns"] for row in pair)
        upper = data["calls"][7]["batch"][0]["request_in_ns"]
        limits = fleet.Limits(4, 8, 3, 5, 1.05, 1.07, .97, "server_itl_ms")
        for slow_client in (0, 1):
            for stamp, valid in ((lower - 1, False), (lower, True),
                                 (upper, True), (upper + 1, False)):
                with self.subTest(slow_client=slow_client, stamp=stamp):
                    data["workers"]["0"]["receipts"][0][0] = stamp
                    path.write_text(json.dumps(data), encoding="utf-8")
                    result = fleet.verify_window(root, __file__, limits=limits)
                    self.assertTrue(result["proof_ok"] and result["drain_ok"])
                    self.assertEqual(result["measurement_valid"], valid)
                    self.assertEqual(result["qualified"], valid)
            pair.reverse()

    def test_receipt_time_is_checked_even_if_drain_replay_fails(self):
        self.assertTrue(self.decode_trial("idle-only")["qualified"])
        root = self.root / "idle-only"
        path = root / "result.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["drains"].pop()
        upper = data["calls"][7]["batch"][0]["request_in_ns"]
        for stamp, valid in ((upper, True), (upper + 1, False)):
            with self.subTest(stamp=stamp):
                data["workers"]["0"]["receipts"][0][0] = stamp
                path.write_text(json.dumps(data), encoding="utf-8")
                result = fleet.verify_window(root, __file__)
                self.assertTrue(result["proof_ok"])
                self.assertFalse(result["drain_ok"] or result["qualified"])
                self.assertEqual(result["measurement_valid"], valid)

    def test_short_and_complete_counters_match_raw_receipts(self):
        short = [1, 3, 49152]
        full = short + [3, 3, 3, 0, 0, 0]

        def check(counters, count):
            data = dict(cols=2048, devices=[0], workers={"0": dict(counters=counters)},
                        decode=False, drains=[])
            # Every arrival consumes an attempt, independent of proof validity.
            receipts = [(i, i != 0) for i in range(count)]
            _check_progress(data, [], {"0": (receipts, [], {}, [])})

        check(short, 0)
        check(short, 3)
        check(full, 3)
        for counters, count in ((short, 4), (full, 2), (full, 4), (full[:5], 3),
                                (short + [3, 2, 2, 0, 0, 0], 3),
                                ([1, 4, 49152], 3), ([1, 0, 0], 0), ([1, True, 16384], 1)):
            with self.subTest(counters=counters, count=count), self.assertRaises(ValueError):
                check(counters, count)

    def test_impossible_baseline_itl_preserves_independent_checks(self):
        result = self.decode_trial("idle-only-impossible-itl")
        self.assertTrue(result["proof_ok"] and result["drain_ok"])
        self.assertFalse(result["qualified"] or result["sample_sufficient"] or result["inference_slo_ok"])

    def test_idle_only_rejects_work_during_acknowledged_hold(self):
        for fault in ("idle-only-busy", "idle-only-duty", "idle-only-growth", "idle-only-missing"):
            with self.subTest(fault=fault):
                result = self.decode_trial(fault)
                self.assertIs(result["decode"], False)
                self.assertTrue(result["proof_ok"] and result["drain_ok"])
                self.assertFalse(result["measurement_valid"] or result["qualified"])

    def test_decode_checks_both_pauses_around_the_probe(self):
        for fault in ("probe-before-grant", "busy-after-decode"):
            with self.subTest(fault=fault):
                result = self.decode_trial(fault)
                self.assertTrue(result["proof_ok"] and result["drain_ok"])
                self.assertFalse(result["measurement_valid"] or result["qualified"])

    def test_idle_renewal_needs_the_entire_quiet_period(self):
        self.assertTrue(self.decode_trial("idle-only-limit")["qualified"])
        early = self.decode_trial("idle-only-early")
        self.assertTrue(early["proof_ok"])
        self.assertFalse(early["drain_ok"] or early["qualified"])

    def test_decode_rejects_full_grant_after_last_payload_before_end(self):
        result = self.decode_trial("early-full")
        self.assertIs(result["decode"], True)
        self.assertTrue(result["proof_ok"])
        self.assertFalse(result["drain_ok"] or result["qualified"])

    def test_no_credit_for_delayed_or_uncovered_receipts(self):
        for fault in ("idle", "delayed", "last", "straddles", "other-device", "partial", "hold",
                      "no-feedback", "bad-tiles", "zero-duty"):
            with self.subTest(fault=fault):
                result = self.decode_trial(fault)
                self.assertTrue(result["proof_ok"] and result["drain_ok"] and result["inference_slo_ok"])
                self.assertFalse(result["qualified"] or result["decode_overlap_ok"])
                if fault in ("partial", "no-feedback", "bad-tiles"):
                    self.assertIsNone(result["decode_overlap"])
                else:
                    self.assertEqual(result["decode_overlap"]["verified_with_progress"], 0)


if __name__ == "__main__":
    unittest.main()
