# SPDX-License-Identifier: MIT
"""Replay reconstructed B55 HOLD cuts. No operator, package imports or device I/O."""
import ast
from copy import deepcopy
from dataclasses import dataclass, fields
import hashlib
import json
import marshal
import os
from pathlib import Path
import re
from types import SimpleNamespace
import unittest


B55 = os.environ.get("WINDOW238_B55")
KIT = os.environ.get("WINDOW238_KIT288")
WORKER = "93345f17f7e5581bf84a154e6b09019278fe313d66588b17a63e07652a927017"
REPORT = "b11f6f0d9c02faedb6d5faf8544a114dbacbdf0476378e95a19c8ea61d671803"
PACKAGE = "16d7ce47dbd6b7a27340967528057d73702f857c0d18cb276381f40bdcd814da"
RANKS = ("0", "1", "2", "3")
INVALID = (ValueError, RuntimeError)


def pinned(path, digest):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError(f"unexpected archive file {path.name}")
    return raw


def extract(env, source, *names):
    """Keep the original validators, with checked_read already bound locally."""
    nodes = []
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) in names:
            env[node.targets[0].id] = ast.literal_eval(node.value)
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in names:
            if node.name == "_audit":
                # Its sole lazy import loads drain_observation. Supply just the
                # checked_read definition, without initializing the observer.
                node.body = [n for n in node.body if not (isinstance(n, ast.If)
                             and isinstance(n.test, ast.Name) and n.test.id == "observe")]
            if any(isinstance(n, (ast.Import, ast.ImportFrom)) for n in ast.walk(node)):
                raise ValueError("unexpected import")
            nodes.append(node)
    exec(compile(ast.Module(nodes, []), "<offline B55>", "exec"), env)
    if not set(names) <= env.keys():
        raise ValueError("missing validator")


def validators(read):
    package = Path(KIT) / "B/package"
    pins = {name: digest for digest, name in
            (line.split() for line in pinned(package / "SHA256SUMS", PACKAGE).decode().splitlines())}
    env = dict(dataclass=dataclass, fields=fields, re=re, marshal=marshal, hashlib=hashlib,
               SimpleNamespace=SimpleNamespace, _read_output=read)
    for name, symbols in (
            ("fleet_geometry.py", ("_PANELS", "FleetGeometry")),
            ("bench_fleet_window.py", ("require",)),
            ("drain_observation.py", ("checked_read",)),
            ("fleet_drain.py", ("_ns", "_check", "_commands", "_record_bytes")),
            ("verify_fleet_window.py", ("_progress",)),
            ("bench_resident_loopback.py", ("_NIF1_TTL_NS", "_check_hold_ack", "_audit"))):
        extract(env, pinned(package / name, pins[name]), *symbols)
    extract(env, pinned(Path(B55) / "release/worker25.py", WORKER), "frozen", "extend")
    extract(env, Path(__file__).with_name("delta291.py").read_bytes(), "refresh291")
    return SimpleNamespace(**env)


def prefix(raw, until):
    """Pick a possible complete-line cut, never recreate the original bytes."""
    for m in re.finditer(rb"^(?:NPROG1 ([0-9]+) |NDRAIN2 (?:[0-9]+ ){5}([0-9]+) )", raw, re.M):
        if int(m[1] or m[2]) >= until:
            return raw[:m.start()]
    raise ValueError("cut outside archived HOLD")


@unittest.skipUnless(B55 and KIT, "provide WINDOW238_B55 and WINDOW238_KIT288")
class Delta(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(B55) / "worker-preserved"
        cls.saved = json.loads(pinned(cls.root / "result.json", REPORT))
        cls.outputs = {k: pinned(cls.root / k / "output", cls.saved["output_sha256"][k])
                       for k in RANKS}
        cls.raw, cls.reads = {}, []

        def read(path):
            key = path.parent.name
            if path != cls.root / key / "output":
                raise ValueError("unexpected path")
            cls.reads.append(key)
            return cls.raw[key]

        cls.audit = validators(read)

    def cut(self, epoch, *, pending=False, renewal=False):
        row = self.saved["probe288"]["fences"][epoch - 1]
        self.assertEqual(row["epoch"], epoch)
        end, now = row["pause"][7], row["still"][4]
        if renewal:
            # First archived heartbeat after the second permission. Frame
            # complete, ACKs not yet stamped. Stop before the next heartbeat.
            i = self.saved["second"]["frame"] + 1
            end = self.saved["frames"][i]["end_ns"]
            now = self.saved["frames"][i + 1]["start_ns"]
        keys = ("K", "cols", "rows", "tile_rows", "tile_cols", "panel_mode",
                "devices", "drain_generations", "observe_drain", "bridge")
        report = {key: self.saved[key] for key in keys}
        report.update(frames=[f for f in self.saved["frames"] if f["end_ns"] <= end],
                      phases=deepcopy(self.saved["phases"][:3]), deliveries=[])
        if epoch == 2:
            report["second"] = {k: v for k, v in self.saved["second"].items()
                                if not k.startswith("handoff_")}
            for key in ("handoff_perf_ns", "handoff_boot_ns"):
                report[key] = self.saved[key]
        for phase in report["phases"]:
            phase["workers"] = {}
        phase.pop("request_end_ns")
        phase["last_ns"] = end
        captured = {}
        until = row["pause"][8] if pending else end
        self.raw.update({k: prefix(raw, until) for k, raw in self.outputs.items()})
        self.audit._audit(self.root, report, capture=captured)
        self.assertEqual(set(captured), set(RANKS))
        if pending:
            self.assertTrue(any(rows for _, _, rows in captured.values()))
        self.raw.update({k: prefix(raw, now) for k, raw in self.outputs.items()})
        self.reads.clear()
        return report, now, (self.audit.frozen(report), captured)

    def compare(self, case, fast):
        report, now, checkpoint = case
        expected = deepcopy(report)
        expected["phases"][-1]["last_ns"] = now
        self.audit._audit(self.root, expected)
        self.reads.clear()
        actual = self.audit.refresh291(self.root, report, now, checkpoint, self.audit)
        self.assertIs(actual, fast)
        if fast:
            self.assertCountEqual(self.reads, RANKS)
        self.assertEqual(report, expected)

    def reject(self, case):
        report, now, checkpoint = case
        expected = deepcopy(report)
        expected["phases"][-1]["last_ns"] = now
        with self.assertRaises(INVALID):
            self.audit._audit(self.root, expected)
        with self.assertRaises(INVALID):
            self.audit.refresh291(self.root, report, now, checkpoint, self.audit)

    def test_both_epochs_with_and_without_preread(self):
        for epoch in (1, 2):
            for pending in (False, True):
                with self.subTest(epoch=epoch, pending=pending):
                    self.compare(self.cut(epoch, pending=pending), True)

    def test_delivery_and_noncanonical_tails(self):
        case = self.cut(2)
        case[0]["deliveries"].append(dict(self.saved["deliveries"][0], perf_ns=case[1] - 1))
        self.compare(case, False)
        for tail in (b"\n", b"OTHER\n", b"NPROG1"):
            with self.subTest(tail=tail):
                case = self.cut(1)
                self.raw["0"] += tail
                self.compare(case, False)
        case = self.cut(1)
        self.raw["0"] += b"NPROG1 123"
        self.reject(case)

    def test_late_renewal_ack(self):
        case = self.cut(2, renewal=True)
        for rank, (before, _, _) in case[2][1].items():
            self.assertIn(b"NDRAIN2 ", self.raw[rank][len(before):])
        self.compare(case, False)
        case = self.cut(2, renewal=True)
        # Corrupt only the newly appended ACK generation on the last rank.
        start = self.raw["3"].rindex(b"NDRAIN2 ")
        i = self.raw["3"].index(b"\n", start) - 1
        raw = self.raw["3"]
        self.raw["3"] = raw[:i] + b"!" + raw[i + 1:]
        self.reject(case)

    def test_prefix_rewrites_even_after_fallback(self):
        for rank in RANKS:
            with self.subTest(rank=rank):
                report, now, checkpoint = self.cut(2)
                self.raw["0"] += b"OTHER\n"
                self.raw[rank] = self.raw[rank][1:]
                with self.assertRaisesRegex(ValueError, "rewritten"):
                    self.audit.refresh291(self.root, report, now, checkpoint, self.audit)

    def test_change_during_full_replay(self):
        for rank in RANKS:
            with self.subTest(rank=rank):
                report, now, checkpoint = self.cut(2)
                self.raw[rank] += b"OTHER\n"

                def replay(*args, **kwargs):
                    # The normal parser ignores both tags, so only the second
                    # prefix check can detect this in-place replacement.
                    self.raw[rank] = self.raw[rank].removesuffix(b"OTHER\n") + b"ALTER\n"
                    self.audit._audit(*args, **kwargs)

                audit = SimpleNamespace(_read_output=self.audit._read_output, _audit=replay)
                with self.assertRaisesRegex(ValueError, "rewritten replay"):
                    self.audit.refresh291(self.root, report, now, checkpoint, audit)

    def test_bad_progress_and_missing_coverage(self):
        for fault in ("duplicate", "grid", "work", "duty", "gap"):
            with self.subTest(fault=fault):
                report, now, checkpoint = self.cut(2)
                raw = self.raw["3"]
                stamp, tiles, _ = self.audit._progress(raw, {})[-1]
                if fault == "gap":
                    now = stamp + 200_000_001
                else:
                    stamp += int(fault != "duplicate")
                    tiles += {"grid": 1, "work": self.audit.FleetGeometry.from_manifest(
                        report).tiles_per_attempt}.get(fault, 0)
                    self.raw["3"] += f"NPROG1 {stamp} {tiles} {int(fault == 'duty')}\n".encode()
                self.reject((report, now, checkpoint))


if __name__ == "__main__":
    unittest.main()
