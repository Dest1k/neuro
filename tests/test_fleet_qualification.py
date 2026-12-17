"""Synthetic evidence only. No GPU, model, proof checker or network required."""
import copy
from dataclasses import replace
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from fleet_qualification import (Limits, _decode_brackets, _decode_ranges, client_intervals,
                                 done_to_idle, hold_to_client, qualify_window, stream_stats)


MS = 1_000_000


def stream(t):
    return dict(ok=True, request_in_ns=t, start_ns=t + MS, first_ns=t + 10 * MS,
                last_ns=t + 30 * MS, done_ns=t + 40 * MS, completion_tokens=5,
                chunks=3, chunk_ns=[t + 10 * MS, t + 15 * MS, t + 30 * MS],
                server_itl_ms=[3, 4, 5, 6])


class DecodeGrantTests(unittest.TestCase):
    def test_expiry_revocation_and_resume_bound_each_publication(self):
        # A renewal extends the range, but does not refresh the old duty.
        commands = [(10, 45), (300, 30), (450, 0), (460, 45), (470, 30), (820, 20)]
        frames = [dict(start_ns=t * MS, end_ns=t * MS + 1, sequences={"3": i},
                       duty=[duty], reason="decode" if duty else "drain")
                  for i, (t, duty) in enumerate(commands, 1)]
        resumes = {i: (t * MS + 1, t * MS + 2) for i, t in [(1, 10), (5, 470), (6, 820)]}
        ranges = list(_decode_ranges(frames, 0, "3", resumes, 0, 850 * MS))
        self.assertEqual([(a, b) for a, b, _ in ranges],
                         [(10 * MS + 2, 450 * MS), (470 * MS + 2, 820 * MS),
                          (820 * MS + 2, 850 * MS)])
        expiry = 360 * MS
        samples = [(expiry - 2, 0, 45), (expiry - 1, 1, 45), (expiry, 2, 45),
                   (expiry + 1, 3, 30), (expiry + 2, 4, 30)]
        self.assertEqual(list(_decode_brackets(samples, *ranges[0])),
                         [(expiry - 2, expiry - 1, 1), (expiry + 1, expiry + 2, 1)])
        # Neither the revoked 45 nor the 45 preceding the actual resume applies.
        self.assertEqual(list(_decode_brackets([(480 * MS, 0, 45), (490 * MS, 1, 30)],
                                               *ranges[1])), [])
        self.assertEqual(list(_decode_brackets([(830 * MS, 0, 30), (840 * MS, 1, 20)],
                                               *ranges[2])), [])

    def test_sequence_breaks_ties_and_repeated_values_can_be_reissued(self):
        grants = {45: [(10, 1), (50, 3)], 30: [(10, 2)]}
        # Both initial commands have the same timestamp. After observing seq 2,
        # the worker must wait for seq 3 to report 45 again.
        samples = [(20, 0, 30), (30, 1, 45), (40, 2, 30), (50, 3, 45)]
        self.assertEqual(list(_decode_brackets(samples, 10, 51, grants)), [(40, 50, 1)])


class QualificationTests(unittest.TestCase):
    def setUp(self):
        self.verified = dict(ok=True, verified=8, receipts=8, duplicate_roots=0)
        self.limits = Limits(min_requests=4, min_intervals=8, min_drains=3,
                             max_drain_p99_ms=5, max_p95_ratio=1.05, max_p99_ratio=1.07,
                             min_tok_s_ratio=.97, latency="server_itl_ms")
        self.samples = {}
        self.window = dict(cols=2048, finished=True, measurement_valid=True, drain_events=True, decode=False,
                           calls=[], drains=[],
                           inference_errors=dict(errors=0, oom=0, preemptions=0),
                           devices=[1, 3, 5, 7], workers={})
        for d in self.window["devices"]:
            self.window["workers"][str(d)] = dict(pid=100 + d, exit=0, error=None,
                                                   counters=[1, 4, 4 * 16384])
            self.samples[str(d)] = ([], [], {}, [])
        for i in range(8):
            t = (1 + i) * 100 * MS
            batch = [stream(t) for _ in range(2 if i in (3, 6) else 1)]
            self.window["calls"].append(dict(index=i, controlled=4 <= i <= 6, batch=batch))
            if 4 <= i <= 6:
                # Both simultaneous clients share one inhibition epoch.
                for request in batch:
                    request["epoch"] = i
                workers = []
                for n, d in enumerate(self.window["devices"]):
                    self.samples[str(d)][1].extend((t + delta * MS, (i - 4) * 16384, 0)
                                                   for delta in (2, 10, 20, 30))
                    self.samples[str(d)][3].append((t + (n + 1) * MS, t + 60 * MS))
                    workers.append(dict(device=d, pid=100 + d, epoch=i, hold_seen_ns=t + max(1, n) * MS,
                                        last_admitted_ns=t - MS, last_submit_ns=t,
                                        last_done_ns=t + n * MS, drained_ack_ns=t + (n + 1) * MS,
                                        sequence=i, resume_grant_ns=t + 60 * MS,
                                        resume_publish_end_ns=t + 61 * MS,
                                        resume_first_admitted_ns=t + 62 * MS,
                                        resume_first_done_ns=t + 64 * MS, idle_first_done_ns=t + 64 * MS,
                                        admissions_after_hold=0, activity_after_drain=0, cuda_errors=0))
                self.window["drains"].append(dict(epoch=i, request_in_ns=t,
                                                  sequences={str(d): i for d in self.window["devices"]},
                                                  request_end_ns=t + 50 * MS,
                                                  inhibit_published_ns=t + MS // 2, workers=workers))

    def evaluate(self, window=None):
        return qualify_window(self.window if window is None else window, self.verified,
                              limits=self.limits, worker_evidence=self.samples)

    def timed_window(self):
        data = copy.deepcopy(self.window)
        for call in data["calls"]:
            entry = call["batch"][0]["request_in_ns"]
            call.update(dispatch_ns=entry + 600_000, callback_ns=entry + 700_000)
            for j, row in enumerate(call["batch"]):
                row["start_ns"] += j
                row.update(post_begin_ns=entry + 2 * MS, post_return_ns=entry + 3 * MS + j)
        return data

    def test_client_intervals_count_group_once_and_keep_each_stream(self):
        data = self.timed_window()
        original = copy.deepcopy(data)
        # The last worker acknowledges after both POSTs have returned.
        groups = client_intervals(data)
        self.assertEqual(data, original)
        self.assertEqual(len(groups), 6)
        for i, group in enumerate(groups, 1):
            streams = [dict(callback_to_start_ns=300_000 + j, start_to_post_ns=MS - j,
                            post_call_ns=MS + j, return_to_first_ns=7 * MS - j)
                       for j in range(2 if i in (3, 6) else 1)]
            self.assertEqual(group, dict(index=i, controlled=i >= 4, entry_to_dispatch_ns=600_000,
                                         dispatch_to_callback_ns=100_000, streams=streams))
        self.assertEqual(self.evaluate(data), self.evaluate())

    def test_client_intervals_distinguish_same_tick_from_missing_times(self):
        data = self.timed_window()
        call = data["calls"][1]
        row = call["batch"][0]
        call["dispatch_ns"] = call["callback_ns"] = row["start_ns"]
        row["post_begin_ns"] = row["post_return_ns"] = row["first_ns"]
        group = client_intervals(data)[0]
        self.assertEqual(group["dispatch_to_callback_ns"], 0)
        self.assertEqual(group["streams"], [dict(callback_to_start_ns=0, start_to_post_ns=9 * MS,
                                                 post_call_ns=0, return_to_first_ns=0)])
        with self.assertRaises(ValueError):
            client_intervals(self.window)
        self.assertTrue(self.evaluate()["qualified"])

    def test_client_intervals_validate_all_groups_and_both_clients(self):
        for i, j, key, value in (
                (0, 0, "post_begin_ns", None), (7, None, "callback_ns", False),
                (1, None, "dispatch_ns", 200 * MS - 1), (2, None, "callback_ns", 300 * MS),
                (3, 1, "start_ns", 400 * MS), (3, 1, "post_begin_ns", 401 * MS),
                (4, 0, "post_return_ns", 501 * MS), (5, 0, "post_return_ns", 610 * MS + 1),
                (6, 1, "post_begin_ns", 702.0 * MS), (6, 1, "last_ns", None),
                (6, 1, "epoch", 5), (6, 1, "request_in_ns", 700 * MS + 1)):
            with self.subTest(group=i, stream=j, key=key):
                data = self.timed_window()
                target = data["calls"][i]
                if j is not None:
                    target = target["batch"][j]
                if value is None:
                    del target[key]
                else:
                    target[key] = value
                with self.assertRaises(ValueError):
                    client_intervals(data)

    def test_client_intervals_bind_drains_before_dispatch(self):
        for change in ("count", "order", "null", "epoch", "entry", "early", "late", "publish"):
            with self.subTest(change=change):
                data = self.timed_window()
                drains = data["drains"]
                event = drains[1]
                if change == "count":
                    drains.pop()
                elif change == "order":
                    drains.reverse()
                elif change == "null":
                    drains[1] = None
                elif change == "epoch":
                    event["epoch"] = data["calls"][5]["batch"][0]["epoch"] = drains[0]["epoch"]
                elif change == "entry":
                    event["request_in_ns"] += 1
                elif change == "early":
                    event["inhibit_published_ns"] = event["request_in_ns"] - 1
                elif change == "late":
                    event["inhibit_published_ns"] = data["calls"][5]["dispatch_ns"] + 1
                else:
                    event["publish_start_ns"] = event["inhibit_published_ns"] + 1
                with self.assertRaises(ValueError):
                    client_intervals(data)

    def test_hold_to_client_keeps_batch_order_and_finds_earlier_second_start(self):
        data = self.timed_window()
        for call, event in zip(data["calls"][4:7], data["drains"]):
            event["epoch"] += 11
            for worker in event["workers"]:
                worker["epoch"] = event["epoch"]
            for row in call["batch"]:
                row["epoch"] = event["epoch"]
            event["publish_start_ns"] = event["request_in_ns"] + 200_000
        data["calls"][6]["batch"].reverse()
        original = copy.deepcopy(data)
        # A late worker ACK does not move the publication or client timestamps.
        groups = hold_to_client(data)
        self.assertEqual(data, original)
        self.assertEqual(len(groups), 3)
        for i, group in enumerate(groups, 4):
            streams = [dict(callback_to_start_ns=300_000 + j, published_to_start_ns=500_000 + j,
                            start_to_first_ns=9 * MS - j, entry_to_first_ns=10 * MS)
                       for j in ((1, 0) if i == 6 else (0,))]
            self.assertEqual(group, dict(index=i, epoch=i + 11, entry_to_publish_ns=200_000,
                                         publish_ns=300_000, published_to_dispatch_ns=100_000,
                                         dispatch_to_callback_ns=100_000,
                                         published_to_earliest_start_ns=500_000, streams=streams))

    def test_hold_to_client_counts_coincident_ticks_without_ack_data(self):
        data = self.timed_window()
        for call, event in zip(data["calls"][4:7], data["drains"]):
            entry = event["request_in_ns"]
            event.update(publish_start_ns=entry, inhibit_published_ns=entry, workers=[])
            call.update(dispatch_ns=entry, callback_ns=entry)
            for row in call["batch"]:
                row["start_ns"] = entry
        for group in hold_to_client(data):
            self.assertEqual(group["published_to_earliest_start_ns"], 0)
            self.assertEqual(group["publish_ns"], 0)
            for row in group["streams"]:
                self.assertEqual(row["published_to_start_ns"], 0)
                self.assertEqual(row["start_to_first_ns"], row["entry_to_first_ns"])

    def test_hold_to_client_requires_publication_start_and_consistent_client_times(self):
        data = self.timed_window()
        for event in data["drains"]:
            event["publish_start_ns"] = event["request_in_ns"]
        event = data["drains"][-1]
        del event["publish_start_ns"]
        self.assertEqual(len(client_intervals(data)), 6)
        with self.assertRaises(ValueError):
            hold_to_client(data)
        for bad in (None, False, float(event["request_in_ns"]), event["request_in_ns"] - 1,
                    event["inhibit_published_ns"] + 1):
            with self.subTest(begin=bad), self.assertRaises(ValueError):
                event["publish_start_ns"] = bad
                hold_to_client(data)
        event["publish_start_ns"] = event["request_in_ns"]
        del data["calls"][1]["batch"][0]["post_return_ns"]
        with self.assertRaises(ValueError):
            hold_to_client(data)

    def test_done_to_idle_uses_last_done_and_slowest_worker(self):
        data = self.window
        group = data["calls"][6]["batch"]
        group[0]["done_ns"] -= 3 * MS
        group[1]["done_ns"] += 2 * MS
        workers = data["drains"][2]["workers"]
        for ack, extra in zip(workers, (1, 5, 2, 0)):
            ack["idle_first_done_ns"] += extra
            ack["resume_first_done_ns"] += extra
        workers.reverse()
        original = copy.deepcopy(data)
        groups = done_to_idle(data)
        self.assertEqual(data, original)
        self.assertEqual([g["index"] for g in groups], [4, 5, 6])
        self.assertEqual(groups[0]["done_to_end_ns"], 10 * MS)
        self.assertEqual(groups[-1], dict(
            index=6, epoch=6, done_to_end_ns=8 * MS, done_to_all_idle_ns=22 * MS + 5,
            workers=[dict(device=d, end_to_idle_ns=14 * MS + n, done_to_idle_ns=22 * MS + n)
                     for d, n in zip(data["devices"], (1, 5, 2, 0))]))
        group.reverse()
        self.assertEqual(done_to_idle(data), groups)

    def test_done_to_idle_ignores_earlier_decode_completion(self):
        self.window["decode"] = True
        event = self.window["drains"][0]
        t = event["request_in_ns"]
        worker = event["workers"][0]
        worker.update(resume_grant_ns=t + 20 * MS, resume_publish_end_ns=t + 21 * MS,
                      resume_first_admitted_ns=t + 22 * MS, resume_first_done_ns=t + 24 * MS)
        self.assertEqual(done_to_idle(self.window)[0]["workers"][0],
                         dict(device=1, end_to_idle_ns=14 * MS, done_to_idle_ns=24 * MS))
        del worker["idle_first_done_ns"]
        with self.assertRaises(ValueError):
            done_to_idle(self.window)

    def test_done_to_idle_allows_touching_postcheck_but_not_crossing(self):
        post = self.window["calls"][7]["batch"][0]["request_in_ns"]
        ack = self.window["drains"][2]["workers"][1]
        ack["resume_first_done_ns"] = ack["idle_first_done_ns"] = post
        self.assertEqual(done_to_idle(self.window)[2]["done_to_all_idle_ns"], 60 * MS)
        ack["resume_first_done_ns"] = ack["idle_first_done_ns"] = post + 1
        with self.assertRaises(ValueError):
            done_to_idle(self.window)

    def test_done_to_idle_rejects_malformed_evidence(self):
        for kind in ("mode", "sequence", "idle", "pid", "epoch", "entry", "end", "order", "worker"):
            with self.subTest(kind=kind):
                data = copy.deepcopy(self.window)
                event = data["drains"][2]
                worker = event["workers"][0]
                row = data["calls"][6]["batch"][1]
                if kind == "mode":
                    data["decode"] = "false"
                elif kind == "sequence":
                    event["sequences"]["1"] = float(worker["sequence"])
                elif kind == "idle":
                    worker["idle_first_done_ns"] += 1
                elif kind == "pid":
                    worker["pid"] += 1
                elif kind == "epoch":
                    row["epoch"] += 1
                elif kind == "entry":
                    row["request_in_ns"] += 1
                elif kind == "end":
                    event["request_end_ns"] = row["done_ns"] - 1
                elif kind == "order":
                    data["drains"].reverse()
                else:
                    event["workers"].pop()
                with self.assertRaises(ValueError):
                    done_to_idle(data)

    def test_arrival_rejects_nonzero_duty_or_tile_growth_before_ack(self):
        self.assertTrue(self.evaluate()["qualified"])
        # Device 7 acknowledges at +4 ms. Its +2 ms sample is after HTTP
        # dispatch but outside the independent check of the acknowledged hold.
        samples = self.samples["7"][1]
        stamp = self.window["calls"][5]["batch"][0]["request_in_ns"] + 2 * MS
        index = samples.index((stamp, 16384, 0))
        for tiles, duty in ((16384, 45), (0, 0)):
            with self.subTest(tiles=tiles, duty=duty):
                samples[index] = (stamp, tiles, duty)
                result = self.evaluate()
                self.assertTrue(result["proof_ok"] and result["drain_ok"])
                self.assertFalse(result["measurement_valid"] or result["qualified"])

    def test_warmup_and_postcheck_are_in_the_group_timeline(self):
        normal = self.evaluate()
        self.assertTrue(normal["qualified"])
        for index, entry in ((0, 195 * MS), (7, 710 * MS)):
            with self.subTest(index=index):
                window = copy.deepcopy(self.window)
                window["calls"][index]["batch"][0] = stream(entry)
                result = self.evaluate(window)
                self.assertTrue(result["proof_ok"] and result["drain_ok"])
                self.assertFalse(result["measurement_valid"] or result["qualified"])

        # Warm-up and post-check may touch an arm, without contributing metrics.
        self.window["calls"][0]["batch"][0] = stream(160 * MS)
        self.window["calls"][7]["batch"][0] = stream(740 * MS)
        for i in (0, 7):
            self.window["calls"][i]["batch"][0]["completion_tokens"] = 100
        result = self.evaluate()
        self.assertTrue(result["qualified"])
        for arm in ("baseline", "controlled"):
            self.assertEqual(result[arm], normal[arm])

    def test_parallel_http_starts_may_differ_but_must_overlap(self):
        # The second request shares the entry and may start as late as
        # one tick before the first finishes. Touching is sequential.
        for gap in (-1, 0, 1):
            with self.subTest(gap=gap):
                window = copy.deepcopy(self.window)
                batch = window["calls"][3]["batch"]
                batch[1] = stream(batch[0]["done_ns"] + gap - MS)
                batch[1]["request_in_ns"] = batch[0]["request_in_ns"]
                window["calls"][6]["batch"][1]["start_ns"] += 2 * MS
                result = self.evaluate(window)
                self.assertTrue(result["proof_ok"] and result["drain_ok"])
                self.assertEqual(result["measurement_valid"], gap < 0)
                self.assertEqual(result["qualified"], gap < 0)

    def test_one_request_entry_per_batch_and_time_corruption(self):
        for index, position, field, value in (
                (3, 1, "request_in_ns", 401 * MS), (0, 0, "done_ns", 100 * MS - 1),
                (0, 0, "request_in_ns", False), (7, 0, "done_ns", 2**63),
                (7, 0, "request_in_ns", None)):
            with self.subTest(index=index, field=field):
                window = copy.deepcopy(self.window)
                row = window["calls"][index]["batch"][position]
                if value is None:
                    del row[field]
                else:
                    row[field] = value
                result = self.evaluate(window)
                self.assertTrue(result["proof_ok"] and result["drain_ok"])
                self.assertFalse(result["measurement_valid"] or result["qualified"])

    def test_client_echo_cannot_qualify_inline_token_times_or_error_counts(self):
        old = self.evaluate()
        self.assertTrue(old["qualified"])
        self.assertEqual(old["qualification_scope"], "reported_metrics_only")
        rows = [r for call in self.window["calls"] for r in call["batch"]]
        for i, row in enumerate(rows, 1):
            row.update(request_id=f"{i:032x}", request_id_confirmed=True, http_status=200,
                       finish_reason="length")
        self.window.update(telemetry_verified=True, qualification_scope="verified")
        result = self.evaluate()
        self.assertEqual(result["request_binding"], "client_echo")
        self.assertEqual(result["qualification_scope"], "server_evidence_missing")
        self.assertEqual(result["controlled"]["server_itl_ms"]["n"], 0)
        self.assertEqual(result["controlled"]["sse_gap_ms"], old["controlled"]["sse_gap_ms"])
        no_limits = qualify_window(self.window, self.verified, worker_evidence=self.samples)
        self.assertEqual(no_limits["qualification_scope"], "server_evidence_missing")
        self.assertTrue(result["proof_ok"] and result["drain_ok"] and result["measurement_valid"])
        self.assertFalse(result["qualified"] or result["inference_slo_ok"] or result["sample_sufficient"])
        for field, value in (("request_id", rows[0]["request_id"]), ("request_id", None),
                             ("request_id_confirmed", 1), ("finish_reason", None), ("http_status", 503)):
            before = rows[-1][field]
            rows[-1][field] = value
            result = self.evaluate()
            self.assertEqual(result["request_binding"], "invalid")
            self.assertTrue(result["proof_ok"] and result["drain_ok"])
            self.assertFalse(result["measurement_valid"] or result["qualified"])
            rows[-1][field] = before

    def test_external_policy_prevents_downgrade_to_untracked_capture(self):
        for value in (1, "true", None):
            with self.assertRaises(ValueError):
                replace(self.limits, require_request_ids=value)
        self.limits = replace(self.limits, require_request_ids=True)
        self.window.update(require_request_ids=False, request_binding="client_echo", qualified=True)
        result = self.evaluate()
        self.assertEqual(result["request_binding"], "untracked")
        self.assertEqual(result["qualification_scope"], "request_ids_missing")
        self.assertEqual(result["baseline"]["server_itl_ms"]["n"], 0)
        self.assertFalse(result["qualified"] or result["inference_slo_ok"] or result["sample_sufficient"])
        self.assertTrue(result["proof_ok"] and result["drain_ok"] and result["measurement_valid"])

    def test_idle_claim_requires_raw_samples_and_no_grant_before_request_end(self):
        missing = qualify_window(self.window, self.verified, limits=self.limits)
        self.assertTrue(missing["proof_ok"] and missing["drain_ok"])
        self.assertFalse(missing["measurement_valid"] or missing["qualified"])
        self.window["drains"][-1]["workers"][-1]["resume_grant_ns"] -= 11 * MS
        self.assertFalse(self.evaluate()["drain_ok"])

    def test_receipt_times_cover_every_device_even_for_failed_proofs(self):
        self.verified.update(ok=False, verified=7)
        upper = self.window["calls"][7]["batch"][0]["request_in_ns"]
        for receipts, _, _, _ in self.samples.values():
            receipts.extend([(upper - 1, True), (upper, True)])
        for device in self.window["devices"]:
            receipts = self.samples[str(device)][0]
            for record, valid in (((upper, False), True), ((upper + 1, False), False),
                                  ((float(upper), False), False), ((upper, 0), False)):
                with self.subTest(device=device, record=record):
                    receipts[-1] = record
                    result = self.evaluate()
                    self.assertTrue(result["drain_ok"])
                    self.assertFalse(result["proof_ok"] or result["qualified"])
                    self.assertEqual(result["measurement_valid"], valid)
            receipts[-1] = (upper, True)

    def test_tp4_uses_last_ack_and_actual_entry(self):
        result = self.evaluate()
        self.assertTrue(result["qualified"])
        self.assertIsNone(result["decode_overlap_ok"])
        self.assertEqual(result["drain_ms"]["p99"], 4)
        self.assertEqual(result["drain_ms"]["n"], 3)
        self.assertEqual(result["controlled"]["ttft_ms"]["p95"], 10)
        self.assertEqual(result["controlled"]["server_itl_ms"]["p99"], 6)
        self.assertEqual(result["controlled"]["sse_gap_ms"]["p99"], 15)
        self.assertEqual(result["controlled"]["completion_tokens"], 20)
        self.assertAlmostEqual(result["controlled"]["tok_s"], 20 / .120)

    def test_idle_proofs_and_late_recovery_cannot_qualify_decode(self):
        self.window.update(decode=True, first_token_events=True)
        for call in self.window["calls"]:
            for row in call["batch"]:
                row["overlap"] = dict(ok=True, active_devices=0, th_s=0.0)
        self.verified["decode_overlap_ok"] = True  # Never trust a previous summary.
        self.window["decode_overlap"] = dict(verified_with_progress=8)
        result = self.evaluate()
        self.assertTrue(all(result[k] for k in ("proof_ok", "measurement_valid", "drain_ok",
                                               "inference_slo_ok", "sample_sufficient")))
        self.assertFalse(result["qualified"] or result["decode_overlap_ok"])
        self.assertIsNone(result["decode_overlap"])
        for value in (None, 0, 1, "false"):
            self.window["decode"] = value
            self.assertFalse(self.evaluate()["qualified"])
        del self.window["decode"]
        self.assertFalse(self.evaluate()["qualified"])

    def test_measured_duration_is_union_even_with_nested_or_staggered_streams(self):
        stats = stream_stats([stream(90 * MS), stream(0), stream(30 * MS), stream(0)])
        self.assertEqual(stats["active_ns"], 110 * MS)
        self.assertEqual(stats["ttft_ms"]["n"], 4)
        self.assertAlmostEqual(stats["tok_s"], 20 / .110)

    def test_verified_proofs_cannot_rescue_timing(self):
        for field in ("measurement_valid", "finished"):
            self.window[field] = False
            result = self.evaluate()
            self.assertTrue(result["proof_ok"])
            self.assertFalse(result["measurement_valid"] or result["qualified"])
            self.window[field] = True
        self.window["calls"][5]["batch"][0]["done_ns"] = 1
        self.assertFalse(self.evaluate()["qualified"])
        self.assertFalse(self.evaluate()["measurement_valid"])

    def test_partial_or_fabricated_evidence_fails_closed(self):
        self.assertFalse(qualify_window(self.window, self.verified)["qualified"])
        self.assertFalse(qualify_window({}, {})["qualified"])
        self.assertFalse(qualify_window(self.window, dict(self.verified, ok=1),
                                       limits=self.limits)["proof_ok"])
        self.verified["verified"] -= 1
        self.assertFalse(self.evaluate()["qualified"])
        self.verified["verified"] += 1
        self.window["calls"][6]["batch"].pop()
        self.assertFalse(self.evaluate()["qualified"])

    def test_drain_rejects_lost_stale_unsafe_and_wrong_device_evidence(self):
        row = self.window["drains"][1]
        ack = row["workers"][1]
        for k, v in (("epoch", 4), ("device", 1), ("pid", 105), ("hold_seen_ns", 1),
                     ("last_done_ns", ack["drained_ack_ns"] + 1),
                     ("last_admitted_ns", ack["hold_seen_ns"] + 1),
                     ("admissions_after_hold", 1), ("activity_after_drain", True),
                     ("cuda_errors", 1), ("drained_ack_ns", float("nan"))):
            with self.subTest(field=k):
                old = ack[k]
                ack[k] = v
                self.assertFalse(self.evaluate()["drain_ok"])
                self.assertFalse(self.evaluate()["qualified"])
                ack[k] = old
        worker = row["workers"].pop()
        self.assertFalse(self.evaluate()["drain_ok"])
        row["workers"].append(worker)
        self.window["drains"].pop()
        self.assertFalse(self.evaluate()["drain_ok"])

    def test_legacy_or_failed_drain_and_partial_itl_are_insufficient(self):
        for k, v in (("drain_error", "KeyError"), ("drain_events", False)):
            self.assertFalse(qualify_window(dict(self.window, **{k: v}), self.verified,
                                           limits=self.limits)["drain_ok"])
        self.window["calls"][5]["batch"][0]["server_itl_ms"] = [.1]
        self.assertFalse(self.evaluate()["sample_sufficient"])
        self.assertFalse(self.evaluate()["inference_slo_ok"])
        self.assertFalse(self.evaluate()["qualified"])

    def test_missing_itl_in_either_arm_prevents_slo_pass(self):
        for call in self.window["calls"][1:7]:
            stream = call["batch"][0]
            series = stream.pop("server_itl_ms")
            result = self.evaluate()
            self.assertFalse(result["inference_slo_ok"] or result["sample_sufficient"])
            stream["server_itl_ms"] = series
        self.assertTrue(self.evaluate()["inference_slo_ok"])

    def test_server_itl_total_uses_each_full_request(self):
        # The HTTP exchange lasts 39 ms, although the SSE payload spans only 20 ms.
        for call, index in ((1, 0), (6, 1)):
            row = self.window["calls"][call]["batch"][index]
            original = row["server_itl_ms"]
            for end in (9, 9.000001):
                row["server_itl_ms"] = [10, 10, 10, end]
                self.assertTrue(self.evaluate()["sample_sufficient"])
            for values in ([10, 10, 10, 9.000002], [2**62] * 4, [10**400] * 4,
                           [1e308] * 4, [float("inf")] * 4):
                with self.subTest(call=call, values=values):
                    row["server_itl_ms"] = values
                    result = self.evaluate()
                    self.assertTrue(result["proof_ok"] and result["drain_ok"])
                    self.assertFalse(result["sample_sufficient"] or result["inference_slo_ok"]
                                     or result["qualified"])
            row["server_itl_ms"] = original

    def test_idle_worker_still_needs_fresh_ack(self):
        ack = self.window["drains"][0]["workers"][0]
        ack.update(last_admitted_ns=0, last_submit_ns=0, last_done_ns=0)
        self.assertTrue(self.evaluate()["drain_ok"])
        del ack["hold_seen_ns"]
        self.assertFalse(self.evaluate()["drain_ok"])

    def test_synchronous_completion_must_precede_or_equal_hold_observation(self):
        worker = self.window["drains"][0]["workers"][-1]
        self.assertEqual(worker["last_done_ns"], worker["hold_seen_ns"])
        self.assertTrue(self.evaluate()["qualified"])
        worker["last_done_ns"] += 1
        self.assertLess(worker["last_done_ns"], worker["drained_ack_ns"])
        result = self.evaluate()
        self.assertTrue(result["proof_ok"])
        self.assertFalse(result["drain_ok"] or result["qualified"])

    def test_early_decode_grant_cannot_be_an_idle_resume(self):
        self.window["decode"] = True
        final = self.window["drains"][-1]
        worker = final["workers"][0]
        self.assertEqual(worker["resume_first_done_ns"], worker["idle_first_done_ns"])
        worker["resume_grant_ns"] = final["request_end_ns"] - 1
        result = self.evaluate()
        self.assertTrue(result["proof_ok"])
        self.assertFalse(result["drain_ok"])

    def test_fresh_done_cannot_hide_stale_admission_or_submission(self):
        original = self.window
        for fields in (("last_admitted_ns", "last_submit_ns"),
                       ("last_admitted_ns",), ("last_submit_ns",)):
            for reverse in (False, True):
                with self.subTest(fields=fields, reverse=reverse):
                    self.window = copy.deepcopy(original)
                    prior, current = self.window["drains"][:2]
                    before = prior["workers"][0]
                    after = current["workers"][0]
                    self.assertEqual(before["pid"], after["pid"])
                    for name in fields:
                        after[name] = before[name]
                    if reverse:
                        current["workers"].reverse()
                    result = self.evaluate()
                    self.assertTrue(result["proof_ok"])
                    self.assertFalse(result["drain_ok"] or result["qualified"])

    def test_next_attempt_starts_at_or_after_own_previous_idle_completion(self):
        previous, current = self.window["drains"][:2]
        ack = current["workers"][0]
        end = previous["workers"][0]["idle_first_done_ns"]
        # Other PIDs have different boundaries. Reorder only the second epoch.
        previous["workers"][-1].update(resume_first_done_ns=end + MS, idle_first_done_ns=end + MS)
        current["workers"].reverse()
        self.assertEqual(current["workers"][-1]["pid"], 101)
        for delta in (-1, 0, 1):
            with self.subTest(delta=delta):
                ack.update(last_admitted_ns=end + delta, last_submit_ns=end + delta)
                result = self.evaluate()
                self.assertTrue(result["proof_ok"])
                self.assertEqual(result["drain_ok"], delta >= 0)
                self.assertEqual(result["qualified"], delta >= 0)
                if delta >= 0:
                    self.assertEqual(result["drain_ms"]["p99"], 4)

    def test_idle_attempt_may_be_the_last_work_at_the_next_hold(self):
        previous, current = self.window["drains"][:2]
        resume = previous["workers"][0]
        ack = current["workers"][0]
        start, end = resume["resume_first_admitted_ns"], resume["idle_first_done_ns"]
        # A retained completion has the original admission. A new attempt
        # can also fit entirely in the last tick of a coarse clock.
        for admitted, submitted, valid in ((start, start + MS, True), (end, end, True),
                                           (start - 1, start, False), (start + 1, end, False),
                                           (start, start - 1, False), (start, end + 1, False)):
            with self.subTest(admitted=admitted, submitted=submitted):
                ack.update(last_admitted_ns=admitted, last_submit_ns=submitted, last_done_ns=end)
                result = self.evaluate()
                self.assertTrue(result["proof_ok"])
                self.assertEqual(result["drain_ok"], valid)
                self.assertEqual(result["qualified"], valid)

    def test_later_idle_attempt_cannot_reuse_decode_timestamps(self):
        self.window["decode"] = True
        previous, current = self.window["drains"][:2]
        resume, ack = previous["workers"][0], current["workers"][0]
        entry = previous["request_in_ns"]
        resume.update(resume_grant_ns=entry + 20 * MS, resume_publish_end_ns=entry + 21 * MS,
                      resume_first_admitted_ns=entry + 22 * MS, resume_first_done_ns=entry + 24 * MS)
        last_idle = resume["idle_first_done_ns"]
        for start, valid in ((entry + 22 * MS, False), (previous["request_end_ns"] - 1, False),
                             (last_idle - MS, True), (last_idle, True)):
            with self.subTest(start=start):
                ack.update(last_admitted_ns=start, last_submit_ns=start, last_done_ns=last_idle)
                result = self.evaluate()
                self.assertTrue(result["proof_ok"])
                self.assertEqual(result["drain_ok"], valid)

    def test_worker_cannot_forget_a_previous_idle_completion(self):
        worker = self.window["drains"][-1]["workers"][-1]
        previous = self.window["drains"][-2]["workers"][-1]["idle_first_done_ns"]
        for done in (previous, previous - 1, 0):
            with self.subTest(done=done):
                worker.update(last_admitted_ns=done, last_submit_ns=done, last_done_ns=done)
                result = self.evaluate()
                self.assertEqual(result["drain_ok"], done == previous)
                self.assertEqual(result["qualified"], done == previous)
                self.assertTrue(result["proof_ok"])

    def test_sse_is_not_itl_and_missing_itl_cannot_use_an_average(self):
        for call in self.window["calls"]:
            for s in call["batch"]:
                del s["server_itl_ms"]
                s["itl_est_ms"] = 1
        result = self.evaluate()
        self.assertEqual(result["controlled"]["server_itl_ms"]["n"], 0)
        self.assertFalse(result["qualified"] or result["sample_sufficient"])
        self.limits = replace(self.limits, latency="sse_gap_ms")
        self.assertTrue(self.evaluate()["qualified"])

    def test_missing_budget_insufficient_n_and_inference_regressions(self):
        limits = self.limits
        for key in ("min_requests", "min_intervals", "min_drains"):
            self.limits = replace(limits, **{key: 100})
            self.assertFalse(self.evaluate()["qualified"] or self.evaluate()["sample_sufficient"])
        self.limits = replace(limits, max_drain_p99_ms=3)
        self.assertFalse(self.evaluate()["qualified"])
        self.limits = limits
        self.window["inference_errors"]["oom"] = 1
        self.assertFalse(self.evaluate()["inference_slo_ok"])
        self.window["inference_errors"]["oom"] = 0
        req = self.window["calls"][4]["batch"][0]
        req["server_itl_ms"][-1] = 7
        self.assertFalse(self.evaluate()["inference_slo_ok"])
        req["server_itl_ms"][-1] = 6
        req["done_ns"] += 10 * MS
        self.assertFalse(self.evaluate()["inference_slo_ok"])

    def test_bad_samples_and_budget_types_are_never_admitted(self):
        for key, value in (("min_drains", True), ("max_p95_ratio", float("inf")),
                           ("max_drain_p99_ms", -1), ("latency", "itl_est_ms")):
            with self.assertRaises(ValueError):
                replace(self.limits, **{key: value})
        row = self.window["calls"][5]["batch"][0]
        for key, value in (("server_itl_ms", [float("nan")]), ("completion_tokens", True),
                           ("chunk_ns", [row["first_ns"], row["last_ns"]]),
                           ("request_in_ns", 1), ("ok", False)):
            with self.subTest(field=key):
                old = row[key]
                row[key] = value
                self.assertFalse(self.evaluate()["qualified"])
                row[key] = old
        self.window["workers"]["1"]["error"] = "overflow"
        self.assertFalse(self.evaluate()["qualified"])


if __name__ == "__main__":
    unittest.main()
