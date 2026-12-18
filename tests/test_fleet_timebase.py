"""One controlled attempt in a complete synthetic client window. No live sources."""

import sys
import unittest
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from fleet_qualification import qualify_window
from fleet_server_evidence import calls_sha256
from fleet_timebase import collect, freeze

if __package__:
    from . import test_fleet_server_evidence as fixtures
else:
    import test_fleet_server_evidence as fixtures


def digest(raw):
    return sha256(raw).hexdigest()


def example(index=6, slot=1):
    trial = fixtures.q.QualificationTests()
    trial.setUp()
    report = trial.timed_window()
    fixtures.correlate(report)
    for call in report["calls"]:
        for row in call["batch"]:
            row.update(
                request_id_mode="json_sse",
                reasoning_chunks=0,
                content_chunks=row["chunks"],
                content_first_ns=row["first_ns"],
                reasoning_first_ns=None,
            )
    for event in report["drains"]:
        event["publish_start_ns"] = event["request_in_ns"] + 250_000
    call = report["calls"][index]
    ids = [row["request_id"] for row in call["batch"]]
    drain = report["drains"][index - 4]
    entry = drain["request_in_ns"]
    group = {
        "source_id": "observer",
        "run": "run-1",
        "group_id": f"group-{index}",
        "index": index,
        "epoch": drain["epoch"],
        "request_ids": ids,
    }
    stream = {
        "slot": slot,
        "attempt": f"attempt-{index}-{slot}",
        "request_id": ids[slot],
    }
    ref = {
        "kernel": "guest-1",
        "boot": "a" * 32,
        "ns_dev": 3,
        "ns_inode": 10,
        "monotonic_offset_ns": 0,
    }
    plan = {
        "group": group,
        "stream": stream,
        "domain": ref,
        "sources": {},
        "request_ids": list(fixtures.REQUEST_IDS),
    }
    for i, role in enumerate(("gate", "client", "gateway", "controller", "engine")):
        proc = {
            "host_pid": 100 + i,
            "pid_ns": 21 if role == "engine" else 20,
            "start_ticks": 500 + i,
            "incarnation": f"instance-{i}",
        }
        plan["sources"][role] = {
            "domain": deepcopy(ref),
            "process": proc,
            "unit": "ns",
            "reader": "perf_counter_ns" if i < 2 else "monotonic_ns",
            "implementation": "clock_gettime(CLOCK_MONOTONIC)",
        }
    link = {"request_id": ids[slot], "engine_id": f"core-{index}-{slot}"}
    control_id = f"{100 + index * 2 + slot:032x}"
    capture = {
        "proxy": dict(**link, control_id=control_id, received_ns=entry + 2_500_000),
        "control": {"control_id": control_id, "admitted_ns": entry + 4_000_000},
        "engine": dict(**link, accepted_ns=entry + 5_000_000),
    }
    seal(report, plan, capture)
    return report, plan, capture


def seal(report, plan, capture):
    """Seal even internally inconsistent cases. The validator must check more than hashes."""
    capture["plan_sha256"] = digest(freeze(plan))
    capture["calls_sha256"] = calls_sha256(report["calls"])
    index = plan["group"]["index"]
    row = report["calls"][index]["batch"][plan["stream"]["slot"]]
    records = {
        "gate": report["drains"][index - 4],
        "client": row,
        "gateway": capture["proxy"],
        "controller": capture["control"],
        "engine": capture["engine"],
    }
    capture["witnesses"] = {}
    for role, record in records.items():
        actor = plan["sources"][role]
        capture["witnesses"][role] = {
            "role": role,
            "group": deepcopy(plan["group"]),
            "continuous": True,
            "stream": None if role == "gate" else deepcopy(plan["stream"]),
            "before": deepcopy(actor),
            "after": deepcopy(actor),
            "record_sha256": digest(freeze(record)),
        }


def evaluate(report, plan, capture):
    a, b = freeze(plan), freeze(capture)
    return collect(report, a, digest(a), b, digest(b))


class TimebaseTests(unittest.TestCase):
    def rejected(self, report, plan, capture, *, reseal=True):
        if reseal:
            seal(report, plan, capture)
        self.assertEqual(evaluate(report, plan, capture), {"status": "incomparable"})

    def test_complete_plan_both_slots_both_post_orders(self):
        for index, slot in ((4, 0), (5, 0), (6, 0), (6, 1)):
            with self.subTest(index=index, slot=slot):
                report, plan, capture = example(index, slot)
                if index == 4:
                    plan["sources"]["client"] = deepcopy(plan["sources"]["gate"])
                    row = report["calls"][4]["batch"][0]
                    row["post_return_ns"] = row["post_begin_ns"] + 1
                    row.update(reasoning_chunks=2, content_chunks=1)
                    row["reasoning_first_ns"], row["content_first_ns"] = (
                        row["first_ns"],
                        row["last_ns"],
                    )
                    seal(report, plan, capture)
                before = deepcopy(report)
                self.assertEqual(
                    evaluate(report, plan, capture),
                    {
                        "status": "comparable",
                        "entry_to_first_ns": 10_000_000,
                        "entry_ttft_ms": 10.0,
                        "client_to_first_ns": 9_000_000 - slot,
                        "entry_to_publish_end_ns": 500_000,
                        "publish_end_to_dispatch_ns": 100_000,
                        "dispatch_to_callback_ns": 100_000,
                        "callback_to_start_ns": 300_000 + slot,
                        "publish_end_to_start_ns": 500_000 + slot,
                        "start_to_post_ns": 1_000_000 - slot,
                        "post_to_gateway_ns": 500_000,
                        "gateway_to_admit_ns": 1_500_000,
                        "admit_to_engine_ns": 1_000_000,
                        "engine_to_client_first_ns": 5_000_000,
                    },
                )
                self.assertEqual(report, before)

    def test_precomputed_intervals_are_not_evidence(self):
        report, plan, capture = example()
        report["calls"][6]["batch"][1]["entry_ttft_ms"] = 777
        seal(report, plan, capture)
        self.assertEqual(evaluate(report, plan, capture)["entry_ttft_ms"], 10.0)
        plan["sources"]["client"]["domain"]["ns_inode"] += 1
        self.rejected(report, plan, capture)

    def test_complete_client_echo_still_lacks_server_evidence(self):
        report, plan, capture = example()
        self.assertEqual(evaluate(report, plan, capture)["status"], "comparable")
        trial = fixtures.q.QualificationTests()
        trial.setUp()
        result = qualify_window(
            report,
            trial.verified,
            limits=replace(trial.limits, require_request_ids=True),
            worker_evidence=trial.samples,
        )
        self.assertFalse(result["qualified"])
        self.assertEqual(result["qualification_scope"], "server_evidence_missing")
        self.assertEqual(result["controlled"]["server_itl_ms"]["n"], 0)

    def test_sealed_foreign_clocks_even_with_valid_order(self):
        for changes in (
            {"ns_inode": 12, "monotonic_offset_ns": 300_000},
            {"ns_inode": 12, "monotonic_offset_ns": -300_000},
            {"ns_inode": 12},
            {"monotonic_offset_ns": 1},
            {"ns_dev": 13},
            {"kernel": "host"},
            {"boot": "b" * 32},
        ):
            with self.subTest(changes=changes):
                report, plan, capture = example()
                plan["sources"]["engine"]["domain"].update(changes)
                self.rejected(report, plan, capture)
        for key, value in (
            ("unit", "s"),
            ("reader", "time_ns"),
            ("reader", "perf_counter_ns"),
            ("implementation", "steady_clock"),
            ("implementation", "CLOCK_REALTIME"),
            ("implementation", "CLOCK_MONOTONIC_RAW"),
        ):
            with self.subTest(key=key, value=value):
                report, plan, capture = example()
                plan["sources"]["controller"][key] = value
                self.rejected(report, plan, capture)
        for key, value in (
            ("boot", "0" * 32),
            ("monotonic_offset_ns", True),
            ("monotonic_offset_ns", None),
        ):
            report, plan, capture = example()
            for domain in [plan["domain"]] + [
                actor["domain"] for actor in plan["sources"].values()
            ]:
                if value is None:
                    del domain[key]
                else:
                    domain[key] = value
            self.rejected(report, plan, capture)

    def test_each_actor_needs_unbroken_identity_and_its_own_record(self):
        sample = example()
        for role in sample[1]["sources"]:
            for key in ("before", "after", "continuous", "record_sha256"):
                with self.subTest(role=role, missing=key):
                    report, plan, capture = deepcopy(sample)
                    del capture["witnesses"][role][key]
                    self.rejected(report, plan, capture, reseal=False)
            for key, value in (
                ("host_pid", 211),
                ("pid_ns", 44),
                ("incarnation", "new"),
                ("start_ticks", 900),
            ):
                with self.subTest(role=role, changed=key):
                    report, plan, capture = deepcopy(sample)
                    capture["witnesses"][role]["after"]["process"][key] = value
                    self.rejected(report, plan, capture, reseal=False)
            for path, value in (
                ("after.domain.boot", "b" * 32),
                ("continuous", False),
                ("group.run", "other"),
                ("stream", {}) if role == "gate" else ("stream.attempt", "prior"),
            ):
                report, plan, capture = deepcopy(sample)
                target = capture["witnesses"][role]
                *parts, key = path.split(".")
                for part in parts:
                    target = target[part]
                target[key] = value
                self.rejected(report, plan, capture, reseal=False)

    def test_no_aliasing_or_inverted_boundaries(self):
        sample = example()
        e = sample[0]["drains"][2]["request_in_ns"]
        for path, value in (
            ("plan.sources.engine.process.incarnation", "instance-2"),
            ("plan.sources.engine.process.host_pid", 102),
            ("plan.request_ids.0", "9" * 32),
            ("report.finished", False),
            ("report.calls.0.batch.0.request_id", fixtures.REQUEST_IDS[8]),
            ("report.calls.7.batch.0.request_id_confirmed", False),
            ("report.calls.3.batch.1.request_id_mode", "header"),
            ("report.calls.6.index", 4),
            ("report.calls.6.callback_ns", e + 99),
            ("report.calls.6.dispatch_ns", e + 900_000),
            ("report.calls.6.batch.0.start_ns", e + 1),
            ("report.calls.6.batch.0.request_id", fixtures.REQUEST_IDS[8]),
            ("report.calls.6.batch.0.epoch", 99),
            ("report.calls.6.batch.0.request_in_ns", e + 1),
            ("report.calls.6.batch.1.request_id_confirmed", False),
            ("report.calls.6.batch.1.done_ns", e + 4_000_000),
            ("report.calls.6.batch.1.chunk_ns.0", e + 1),
            ("report.calls.6.batch.1.content_first_ns", None),
            ("report.calls.6.batch.1.content_chunks", 0),
            ("report.calls.6.batch.0.content_chunks", 1),
            ("report.calls.6.batch.1.reasoning_chunks", 2),
            ("report.drains.2.request_end_ns", e + 1),
            ("report.drains.2.epoch", 99),
            ("report.drains.2.request_in_ns", True),
            ("report.drains.2.inhibit_published_ns", e + 2_000_000),
            ("capture.proxy.request_id", "f" * 32),
            ("capture.engine.engine_id", "other"),
            ("capture.control.control_id", "d" * 32),
            ("capture.control.request_id", "e" * 32),
            ("capture.engine.accepted_ns", float(e + 5_000_000)),
            ("capture.engine.accepted_ns", e + 3_000_000),
            ("capture.engine.accepted_ns", e + 11_000_000),
            ("capture.proxy.received_ns", e + 1),
        ):
            with self.subTest(path=path, value=value):
                report, plan, capture = deepcopy(sample)
                target = {"report": report, "plan": plan, "capture": capture}
                *parts, key = path.split(".")
                for part in parts:
                    target = target[int(part) if isinstance(target, list) else part]
                target[int(key) if isinstance(target, list) else key] = value
                self.rejected(report, plan, capture)

    def test_preserve_external_pins_and_join(self):
        sample = example()
        report, plan, capture = sample
        a, b = freeze(plan), freeze(capture)
        duplicate = b'{"proxy":{},' + b[1:]
        for pa, pb, raw in (
            ("0" * 64, digest(b), b),
            (digest(a), "0" * 64, b),
            (digest(a), digest(duplicate), duplicate),
        ):
            self.assertEqual(
                collect(report, a, pa, raw, pb), {"status": "incomparable"}
            )
        for edit in (
            lambda r, c: r["calls"][6].update(
                dispatch_ns=r["calls"][6]["dispatch_ns"] + 1
            ),
            lambda r, c: r["drains"][2].update(sequences={}),
            lambda r, c: c.update(plan_sha256="b" * 64),
            lambda r, c: c["engine"].update(accepted_ns=c["engine"]["accepted_ns"] + 1),
            lambda r, c: c["witnesses"]["engine"]["stream"].update(slot=0),
            lambda r, c: c["witnesses"]["client"]["group"].update(source_id="other"),
            lambda r, c: c["witnesses"]["gateway"].update(role="client"),
            lambda r, c: c["witnesses"]["gate"]["group"].update(group_id="other"),
            lambda r, c: c["witnesses"].pop("controller"),
        ):
            report, plan, capture = deepcopy(sample)
            edit(report, capture)
            self.rejected(report, plan, capture, reseal=False)
