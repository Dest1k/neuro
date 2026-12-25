# SPDX-License-Identifier: MIT
"""Synthetic CUPTI kernel9 conversion through the pinned real calculators."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from types import ModuleType
import unittest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(HERE))
from traceinput612 import convert, convert_sqlite

PIN = "74ef825b72d6fa5b17156de1c08ed397c776cee3"
SOURCES = {
    "kernels359": "acddf2b3757bc1c1d852917e831ac5e67cb824d84a9abef2cc73519fa93bcfb7",
    "bound370": "f6b012be1790ef1eda723321520105d6d7d82e98ebafb9bbd74fd6a410047f91",
    "flow428": "625261807d493863ffa58418d3744e63e586adc750b57be1293c9bc4170b303b",
    "common444": "c7dda5743b2baab3bc6493592cd2b00501c8878e8a1787b4c15e88e97cb324b1",
    "sweep445": "635d5f865d9bf24b494a1a07e393d1a01969ffdcb1ef94c61542ad86b61792ff",
}
CLOCK = "fixture-monotonic"
DECODE = "decode-epoch-fixture"
GENERATION = "capture-generation-fixture"
BOOT = "boot-fixture"
WINDOWS = ((10, 40), (50, 80))
KRAKEN = {
    "0": ((12, 30), (55, 70)),
    "1": ((14, 31), (56, 71)),
    "2": ((13, 29), (54, 69)),
    "3": ((15, 28), (57, 72)),
}


def context_identity(rank, role):
    return f"context-fixture-{rank}-{role}"


def context_number(rank, role):
    return 1000 + (role == "kraken")


def process_number(rank, role):
    return 100 + int(rank) * 10 + (role == "kraken")


def correlation(rank, index):
    return int(rank) * 100 + index + 1


def expected_map():
    result = {}
    for rank in ("0", "1", "2", "3"):
        row = {
            "uuid": f"GPU-{int(rank) + 1:032x}",
            "deviceId": 0,
        }
        for role in ("decode", "kraken"):
            process = process_number(rank, role)
            context = context_number(rank, role)
            row.update({
                f"{role}_context": context_identity(rank, role),
                f"{role}_processId": process,
                f"{role}_process_generation": f"process-generation-{process}",
                f"{role}_context_generation": f"context-generation-{context}",
            })
        result[rank] = row
    return result


def direct_cards():
    cards = {}
    for rank in ("0", "1", "2", "3"):
        events = [("decode", context_identity(rank, "decode"), 0, 100)]
        events.extend(("kraken", context_identity(rank, "kraken"), start, end)
                      for start, end in KRAKEN[rank])
        cards[rank] = {
            "uuid": f"GPU-{int(rank) + 1:032x}",
            "clock_id": CLOCK,
            "decode_context": context_identity(rank, "decode"),
            "kraken_context": context_identity(rank, "kraken"),
            "coverage_ns": (0, 100),
            "error_ns": 1,
            "lost": 0,
            "events": events,
        }
    return cards


def raw_fixture():
    raw = {
        "schema": "cupti-kernel9-launch-binding.v1",
        "clock_id": CLOCK,
        "decode_id": DECODE,
        "generation": GENERATION,
        "boot_id": BOOT,
        "ranks": {},
        "contexts": [],
        "api": [],
        "bindings": [],
        "kernels": [],
    }
    for rank in ("0", "1", "2", "3"):
        device = 0
        raw["ranks"][rank] = {
            "uuid": f"GPU-{int(rank) + 1:032x}",
            "deviceId": device,
            "decode_contextId": context_number(rank, "decode"),
            "kraken_contextId": context_number(rank, "kraken"),
            "decode_processId": process_number(rank, "decode"),
            "kraken_processId": process_number(rank, "kraken"),
            "coverage_ns": [0, 100],
            "coverage_gaps": 0,
            "unclassified": 0,
            "error_ns": 1,
            "lost": 0,
        }
        for role in ("decode", "kraken"):
            process = process_number(rank, role)
            context = context_number(rank, role)
            raw["contexts"].append({
                "deviceId": device,
                "contextId": context,
                "processId": process,
                "process_generation": f"process-generation-{process}",
                "context_generation": f"context-generation-{context}",
                "identity": context_identity(rank, role),
                "boot_id": BOOT,
            })
        events = [("decode", 0, 100)]
        events.extend(("kraken", start, end) for start, end in KRAKEN[rank])
        for index, (role, start, end) in enumerate(events):
            cid = correlation(rank, index)
            process = process_number(rank, role)
            context = context_number(rank, role)
            stream = 10 + (role == "kraken")
            raw["api"].append({
                "kind": "CUPTI_ACTIVITY_KIND_RUNTIME",
                "correlationId": cid,
                "processId": process,
                "threadId": 10000 + process,
                "returnValue": 0,
            })
            raw["bindings"].append({
                "correlationId": cid,
                "rank": rank,
                "role": role,
                "role_source": "engine-nvtx",
                "decode_id": DECODE,
                "generation": GENERATION,
                "processId": process,
                "threadId": 10000 + process,
                "deviceId": device,
                "contextId": context,
                "streamId": stream,
            })
            raw["kernels"].append({
                "kind": "CUPTI_ACTIVITY_KIND_CONCURRENT_KERNEL",
                "name": "deliberately.shared.name",
                "start": start,
                "end": end,
                "deviceId": device,
                "contextId": context,
                "streamId": stream,
                "correlationId": cid,
                "processId": process,
                "graphId": 0,
                "graphNodeId": 0,
            })
    raw["kernels"].reverse()
    return raw


def global_pid(pid):
    return pid << 24


def global_tid(pid, tid):
    return (pid << 24) | tid


def sqlite_fixture():
    raw = raw_fixture()
    database = sqlite3.connect(":memory:")
    database.executescript("""
        CREATE TABLE CUPTI_ACTIVITY_KIND_KERNEL (
            start INTEGER NOT NULL, end INTEGER NOT NULL, deviceId INTEGER NOT NULL,
            contextId INTEGER NOT NULL, streamId INTEGER NOT NULL, correlationId INTEGER,
            globalPid INTEGER, graphId INTEGER, graphNodeId INTEGER);
        CREATE TABLE CUPTI_ACTIVITY_KIND_RUNTIME (
            globalTid INTEGER, correlationId INTEGER, returnValue INTEGER NOT NULL);
        CREATE TABLE TARGET_INFO_CUDA_DEVICE (
            gpuId INTEGER, cudaId INTEGER NOT NULL, pid INTEGER NOT NULL, uuid TEXT);
        CREATE TABLE TARGET_INFO_GPU (id INTEGER NOT NULL, uuid TEXT);
    """)
    for rank, row in raw["ranks"].items():
        device = row["deviceId"]
        database.execute("INSERT INTO TARGET_INFO_GPU VALUES (?, ?)", (int(rank), row["uuid"]))
        for role in ("decode", "kraken"):
            process = process_number(rank, role)
            database.execute("INSERT INTO TARGET_INFO_CUDA_DEVICE VALUES (?, ?, ?, ?)",
                             (int(rank), device, process, row["uuid"]))
    for row in raw["kernels"]:
        database.execute("INSERT INTO CUPTI_ACTIVITY_KIND_KERNEL VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (
            row["start"], row["end"], row["deviceId"], row["contextId"], row["streamId"],
            row["correlationId"], global_pid(row["processId"]), row["graphId"],
            row["graphNodeId"]))
    for row in raw["api"]:
        database.execute("INSERT INTO CUPTI_ACTIVITY_KIND_RUNTIME VALUES (?, ?, ?)", (
            global_tid(row["processId"], row["threadId"]), row["correlationId"],
            row["returnValue"]))
    manifest = deepcopy(raw)
    del manifest["api"], manifest["kernels"]
    return database, manifest


def by_correlation(rows, cid):
    return next(row for row in rows if row["correlationId"] == cid)


class TraceInput612Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        package_name = "traceinput612_pinned"
        package = ModuleType(package_name)
        package.__path__ = []
        sys.modules[package_name] = package
        for name, digest in SOURCES.items():
            path = f"tools/experiments/gb202/decode359/{name}.py"
            source = subprocess.check_output(["git", "-C", str(REPO), "show", f"{PIN}:{path}"])
            if sha256(source).hexdigest() != digest:
                raise RuntimeError(f"unexpected pinned {name} source")
            module = ModuleType(f"{package_name}.{name}")
            module.__package__ = package_name
            sys.modules[module.__name__] = module
            setattr(package, name, module)
            exec(compile(source, f"pinned-{name}.py", "exec"), module.__dict__)
        cls.bound = sys.modules[f"{package_name}.bound370"]
        cls.sweep = sys.modules[f"{package_name}.sweep445"]

    def convert(self, raw):
        return convert(raw, expected=expected_map(), decode_id=DECODE, clock_id=CLOCK)

    def reject(self, change, reason):
        raw = raw_fixture()
        change(raw)
        with self.assertRaisesRegex(ValueError, reason):
            self.convert(raw)

    def reject_sqlite(self, change, reason):
        database, manifest = sqlite_fixture()
        try:
            change(database, manifest)
            with self.assertRaisesRegex(ValueError, reason):
                convert_sqlite(database, manifest, expected=expected_map(),
                               decode_id=DECODE, clock_id=CLOCK)
        finally:
            database.close()

    def test_positive_matches_bound370_and_sweep445(self):
        converted = self.convert(raw_fixture())
        direct = direct_cards()
        expected = expected_map()
        kwargs = dict(expected=expected, clock_id=CLOCK, decode_error_ns=1)
        actual_summary = self.bound.summarize_bound(
            converted, decode_ns=(10, 80), **kwargs)
        direct_summary = self.bound.summarize_bound(
            direct, decode_ns=(10, 80), **kwargs)
        self.assertEqual(actual_summary, direct_summary)
        self.assertEqual(actual_summary["unknown"], {})
        actual_sweep = self.sweep.combine_bound(converted, intervals=WINDOWS, **kwargs)
        direct_sweep = self.sweep.combine_bound(direct, intervals=WINDOWS, **kwargs)
        self.assertEqual(actual_sweep, direct_sweep)
        self.assertIsNotNone(actual_sweep["all_four"])
        for rank in ("0", "1", "2", "3"):
            self.assertEqual({key: value for key, value in converted[rank].items()
                              if key != "events"},
                             {key: value for key, value in direct[rank].items()
                              if key != "events"})
            self.assertEqual(sorted(converted[rank]["events"]), sorted(direct[rank]["events"]))

    def test_name_and_timestamp_coincidence_do_not_bind_role(self):
        raw = raw_fixture()
        for index, kernel in enumerate(raw["kernels"]):
            kernel["name"] = f"unrelated-{index}"
        baseline = self.convert(raw_fixture())
        self.assertEqual(self.convert(raw), baseline)
        self.reject(lambda raw: raw["bindings"].remove(
            by_correlation(raw["bindings"], correlation("0", 0))), "correlation coverage")
        self.reject(lambda raw: by_correlation(
            raw["bindings"], correlation("0", 0)).update(role_source="kernel-name"),
            "role source")

    def test_timestamp_and_graph_rejections(self):
        for start, end in ((0, 0), (20, 10), (10, 10), (-1, 10), (1.0, 10)):
            with self.subTest(start=start, end=end):
                self.reject(lambda raw, a=start, b=end: by_correlation(
                    raw["kernels"], correlation("0", 0)).update(start=a, end=b),
                    "device timestamp")
        self.reject(lambda raw: by_correlation(
            raw["kernels"], correlation("0", 0)).update(graphId=1), "graph launch")
        self.reject(lambda raw: by_correlation(
            raw["kernels"], correlation("0", 0)).update(graphId=False), "graphId")
        self.reject(lambda raw: by_correlation(
            raw["kernels"], correlation("0", 0)).update(kind="CUPTI_ACTIVITY_KIND_MEMCPY"),
            "kernel9 record")

    def test_loss_gap_error_and_coverage_rejections(self):
        for field, value, reason in (
                ("lost", 1, "dropped records"),
                ("lost", None, "rank lost"),
                ("coverage_gaps", 1, "coverage gap"),
                ("coverage_gaps", None, "rank coverage_gaps"),
                ("unclassified", 1, "unclassified kernel"),
                ("error_ns", None, "rank error_ns"),
                ("error_ns", -1, "rank error_ns"),
                ("coverage_ns", [0, 50], "kernel outside coverage")):
            with self.subTest(field=field, value=value):
                self.reject(lambda raw, f=field, v=value: raw["ranks"]["0"].update({f: v}), reason)

    def test_launch_api_and_correlation_rejections(self):
        cid = correlation("0", 0)
        self.reject(lambda raw: raw["api"].remove(by_correlation(raw["api"], cid)),
                    "correlation coverage")
        self.reject(lambda raw: raw["kernels"].remove(by_correlation(raw["kernels"], cid)),
                    "correlation coverage")
        self.reject(lambda raw: by_correlation(raw["api"], cid).update(returnValue=1),
                    "launch returnValue")
        self.reject(lambda raw: by_correlation(raw["api"], cid).update(processId=999),
                    "launch process")
        self.reject(lambda raw: by_correlation(raw["bindings"], cid).update(streamId=99),
                    "launch stream")
        self.reject(lambda raw: by_correlation(
            raw["kernels"], correlation("1", 0)).update(correlationId=cid),
            "duplicate kernel correlation")

    def test_device_rank_and_generation_rejections(self):
        self.reject(lambda raw: raw["ranks"]["0"].update(deviceId=1), "rank device")
        self.reject(lambda raw: raw["ranks"]["0"].update(uuid=raw["ranks"]["1"]["uuid"]),
                    "rank GPU")
        self.reject(lambda raw: by_correlation(
            raw["bindings"], correlation("0", 0)).update(rank="1"), "launch rank/device")
        self.reject(lambda raw: by_correlation(
            raw["kernels"], correlation("0", 0)).update(deviceId=9), "kernel process/device")
        self.reject(lambda raw: by_correlation(
            raw["bindings"], correlation("0", 0)).update(deviceId=True), "launch deviceId")
        self.reject(lambda raw: by_correlation(
            raw["bindings"], correlation("0", 0)).update(generation="stale"), "generation")
        raw = raw_fixture()
        expected = expected_map()
        expected["2"]["decode_processId"] = expected["1"]["decode_processId"]
        with self.assertRaisesRegex(ValueError, "duplicate expected process/device"):
            convert(raw, expected=expected, decode_id=DECODE, clock_id=CLOCK)

    def test_context_identity_and_decode_rejections(self):
        cid = correlation("0", 0)
        self.reject(lambda raw: (
            by_correlation(raw["bindings"], cid).update(contextId=1001),
            by_correlation(raw["kernels"], cid).update(contextId=1001)), "launch role context")
        self.reject(lambda raw: raw["contexts"][0].update(identity="unrelated"), "rank decode context")
        self.reject(lambda raw: raw["contexts"][0].update(process_generation=""), "process_generation")
        self.reject(lambda raw: raw["contexts"][0].update(context_generation=""), "context_generation")
        self.reject(lambda raw: raw["contexts"][0].update(process_generation="stale"),
                    "rank decode process_generation")
        self.reject(lambda raw: raw["contexts"][0].update(context_generation="stale"),
                    "rank decode context_generation")
        self.reject(lambda raw: raw.update(decode_id="other-decode"), "decode association")
        self.reject(lambda raw: raw.update(clock_id="other-clock"), "clock")
        self.reject(lambda raw: raw.update(boot_id="other-boot"), "context boot")

    def test_nsys_sqlite_positive_matches_real_calculator(self):
        database, manifest = sqlite_fixture()
        database.commit()
        try:
            with tempfile.TemporaryDirectory(dir=REPO) as directory:
                path = Path(directory) / "traceinput612-fixture.sqlite"
                target = sqlite3.connect(path)
                database.backup(target)
                target.close()
                converted = convert_sqlite(path, manifest, expected=expected_map(),
                                           decode_id=DECODE, clock_id=CLOCK)
        finally:
            database.close()
        kwargs = dict(expected=expected_map(), decode_ns=(10, 80),
                      decode_error_ns=1, clock_id=CLOCK)
        self.assertEqual(self.bound.summarize_bound(converted, **kwargs),
                         self.bound.summarize_bound(direct_cards(), **kwargs))

    def test_nsys_sqlite_rejects_missing_mappings_and_process_mismatch(self):
        self.reject_sqlite(lambda db, manifest: db.execute(
            "DELETE FROM TARGET_INFO_CUDA_DEVICE WHERE pid = ?",
            (process_number("0", "decode"),)), "CUDA device mapping")
        self.reject_sqlite(lambda db, manifest: db.execute(
            "UPDATE TARGET_INFO_GPU SET uuid = ? WHERE id = 0",
            ("GPU-ffffffffffffffffffffffffffffffff",)), "GPU UUID mapping")
        self.reject_sqlite(lambda db, manifest: db.execute(
            "UPDATE CUPTI_ACTIVITY_KIND_KERNEL SET globalPid = ? WHERE correlationId = ?",
            (global_pid(999), correlation("0", 0))), "kernel process/device")
        self.reject_sqlite(lambda db, manifest: db.execute(
            "UPDATE CUPTI_ACTIVITY_KIND_RUNTIME SET globalTid = ? WHERE correlationId = ?",
            (global_tid(999, 7), correlation("0", 0))), "launch process")
        self.reject_sqlite(lambda db, manifest: db.execute(
            "DELETE FROM CUPTI_ACTIVITY_KIND_RUNTIME WHERE correlationId = ?",
            (correlation("0", 0),)), "correlation coverage")
        self.reject_sqlite(lambda db, manifest: db.execute(
            "UPDATE CUPTI_ACTIVITY_KIND_KERNEL SET globalPid = ? WHERE correlationId = ?",
            (global_pid(process_number("0", "decode")) + 1, correlation("0", 0))),
            "kernel globalPid")
        self.reject_sqlite(lambda db, manifest: db.execute("DROP TABLE TARGET_INFO_GPU"),
                           "SQLite export schema")

    def test_incomplete_or_ambiguous_record_sets_are_rejected(self):
        raw = raw_fixture()
        del raw["ranks"]["3"]
        with self.assertRaisesRegex(ValueError, "TP4 rank coverage"):
            self.convert(raw)
        self.reject(lambda raw: raw["api"].append(dict(raw["api"][0], correlationId=9000)),
                    "correlation coverage")
        self.reject(lambda raw: raw["contexts"].append(dict(raw["contexts"][0])),
                    "duplicate context")
        self.reject(lambda raw: by_correlation(
            raw["bindings"], correlation("0", 0)).update(decode_id="other-decode"),
            "decode association")


if __name__ == "__main__":
    unittest.main()
