# SPDX-License-Identifier: MIT
"""Pure guest mocks, strict reply checks and optional offline assembly of both legs."""
import ast
import builtins
from copy import deepcopy
import ctypes
import hashlib
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import calendar351 as cal, session

PINS = [f"GPU-{i:08x}-0000-0000-0000-00000000000{i}" for i in range(4)]
CFG = dict(boot="mock", instance="test", physical_uuids=PINS)
SECOND = 1_000_000_000


def synthetic(fault=None, rendered=None):
    """Run the exact fragment. Only a fake library and a simulated clock are visible."""
    trace = []

    class Library:
        def __getattr__(self, name):
            def call(*args):
                trace.append(name)
                if name == fault:
                    return 17
                if name == "nvmlDeviceGetCount_v2":
                    args[0]._obj.value = 3 if fault == "count" else 4
                elif name == "nvmlDeviceGetHandleByIndex_v2":
                    args[1]._obj.value = 1 if fault == "duplicate" else args[0]+1
                elif name == "nvmlDeviceGetUUID":
                    i = args[0].value-1
                    args[1].value = PINS[3-i if fault == "order" else i].encode()
                elif name == "nvmlDeviceGetTemperature":
                    args[-1]._obj.value = 91 if fault == "hot" else 90
                elif name == "nvmlDeviceGetCurrentClocksThrottleReasons":
                    args[-1]._obj.value = {"sw": 32, "hw": 64}.get(fault, 4)
                elif name not in ("nvmlInit_v2", "nvmlShutdown"):
                    raise ValueError(name)
                return 0
            return call

    fake = SimpleNamespace(CDLL=lambda _: Library(), **{key: getattr(ctypes, key) for key in
                           ("byref", "c_void_p", "create_string_buffer", "c_uint", "c_ulonglong")})

    def identify():
        trace.append("identify")
        if fault == "identity":
            raise ValueError("identity changed")

    clock = iter((301, 500) if rendered is None else (100, 300, 301, 500))
    wall = iter((900, 1100))
    outputs = []
    identities = []

    def path(name):
        data = {"/proc/sys/kernel/random/boot_id": b"boot", "/etc/machine-id": b"instance"}[name]
        identities.append(name)
        return SimpleNamespace(read_bytes=lambda: data)

    def timers(command, timeout):
        if command[:2] != ["systemctl", "list-timers"] or timeout != 3:
            raise ValueError("unexpected timer request")
        return b"[{}]"

    fake_time = SimpleNamespace(CLOCK_BOOTTIME=7, clock_gettime_ns=lambda _: next(clock),
                               time_ns=lambda: next(wall))
    mocks = dict(ctypes=fake, hashlib=hashlib, json=json, pathlib=SimpleNamespace(Path=path),
                 sys=SimpleNamespace(flags=SimpleNamespace(isolated=True)), time=fake_time,
                 os=SimpleNamespace(geteuid=lambda: 0, path=SimpleNamespace(lexists=lambda _: False)),
                 subprocess=SimpleNamespace(check_output=timers))
    env = dict(time=fake_time, identify=identify,
               __builtins__=dict(vars(builtins), __import__=lambda name, *_: mocks[name],
                                 print=outputs.append))
    if rendered is not None:
        exec(rendered, env)
        if len(identities) != 6 or len(outputs) != 1:
            raise ValueError("expected three identity checks and one reply")
        return json.loads(outputs[0]), trace
    exec(cal.template().replace("__BOUND_UUIDS__", repr(tuple(PINS))), env)
    return dict(boot="mock", instance="test", begin=100, end=300, lower=900, upper=1100,
                rows=[{}], thermal351=env["thermal351"]), trace


class Contract(unittest.TestCase):
    def test_exact_limit_and_shutdown(self):
        reply, calls = synthetic()
        self.assertEqual(len(calls), 20)
        self.assertEqual(calls[-2:], ["nvmlShutdown", "identify"])
        self.assertNotIn(PINS[0], json.dumps(reply))
        self.assertIsNone(cal._check351(reply, CFG, 8*SECOND-1))

    def test_incomplete_or_wrong_device(self):
        reply, _ = synthetic()
        names = {name for name, _ in reply["thermal351"]["codes"]}
        for problem in sorted(names | {"count", "order", "duplicate", "sw", "hw", "hot", "identity"}):
            with self.subTest(problem=problem), self.assertRaises(ValueError):
                bad, calls = synthetic(problem)
                self.assertEqual(calls[-1], "identify")
                self.assertEqual(calls.count("nvmlShutdown"), int(problem != "nvmlInit_v2"))
                cal._check351(bad, CFG, SECOND)

    def test_positive_summary_cannot_mask_bad_fields(self):
        sample, _ = synthetic()
        changes = (("cards.0.index", False), ("cards.0.thermal", False), ("cards.3.thermal", 32),
                   ("cards.2.bound", 1), ("cards.1.celsius", True), ("cards.0.celsius", 91),
                   ("cards.1.celsius", 0), ("codes.0.1", False), ("codes.18.0", "nvmlInit_v2"),
                   ("codes.16.1", 1), ("codes.4", []), ("identity_ok", 1), ("complete", 1),
                   ("stock_ok", 1), ("errors", ["unknown"]), ("begin", 299), ("end", 301),
                   ("end", 100+5*SECOND), ("end", 100+5*SECOND+1))
        for path, value in changes:
            item = deepcopy(sample)
            obj = item["thermal351"]
            *keys, field = [int(k) if k.isdigit() else k for k in path.split(".")]
            for key in keys:
                obj = obj[key]
            obj[field] = value
            with self.subTest(path=path, value=value), self.assertRaises(ValueError):
                cal._check351(item, CFG, SECOND)

    def test_original_clocks_and_shape(self):
        reply, _ = synthetic()
        for delta in (0, True, 8*SECOND, 9*SECOND):
            with self.assertRaises(ValueError):
                cal._check351(reply, CFG, delta)
        for changes in (dict(instance="other"), dict(boot="new"), dict(end=99), dict(rows=[]),
                        dict(upper=1100+20_000_000), dict(grant=False), dict(begin=True)):
            with self.assertRaises(ValueError):
                cal._check351(reply | changes, CFG, SECOND)
        del reply["thermal351"]
        with self.assertRaises(ValueError):
            cal._check351(reply, CFG, SECOND)


INPUTS = ("KIT342", "OPERATOR", "A54", "CALENDAR351")


@unittest.skipUnless(all("WINDOW238_"+name in os.environ for name in INPUTS), "private evidence")
class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        kit, op, last, diag = (Path(os.environ["WINDOW238_"+name]) for name in INPUTS)
        cls.kit, cls.diag = kit, diag
        cls.operator = op.read_text()
        source = (last / "controller.py").read_text()
        tail = source[source.index("def calendar_code(cfg):"):]
        session._pin(tail, "77459b07f549b1b6fd5815c0c353bedfd9dbd13dd9d32288b2757ffe26b940ad")
        ns = {}
        exec(compile(tail, "<calendar-source-only>", "exec"), ns)
        cls.original = staticmethod(ns["calendar_code"])

    def test_both_legs_and_sibling_reader(self):
        for leg in "AB":
            prior = (self.kit / leg / "session81.py").read_text()
            generated = cal.adapt(prior, leg, self.operator)
            module = ast.parse(generated)
            for fn in ("_open281", "_calendar281", "_remaining281"):
                marker = next(node for node in module.body if getattr(node, "name", "") == fn)
                self.assertIn(ast.get_source_segment(generated, marker), prior)
            self.assertEqual(generated.count("_interval_source348(last, cfg)"), 2 if leg == "A" else 0)
            code = session._assemble_verified(generated, self.operator)
            markers = ("_code351(", "before351=stamp()", "submit('calendar',code,8)",
                       "elapsed351=stamp()-before351", "_calendar281(last,b.cfg,calendar)",
                       "ctl['diagnosis'](calendar['rows'],(e+999)//1000)", "if hits:raise",
                       "_check351(calendar,b.cfg,elapsed351)", "new_open();continuity()",
                       "ctl['check_age'](t,stamp(),'spend')", "save(folder/'intent.json',meta)",
                       "ledger_hash=append_record(")
            positions = [code.index(part) for part in markers]
            self.assertEqual(positions, sorted(positions))
            with self.assertRaises(ValueError):
                cal.adapt(generated, leg, self.operator)

    def test_rendered_guest_with_fake_imports_only(self):
        cfg = dict(CFG, boot=sha256(b"boot").hexdigest(), instance=sha256(b"instance").hexdigest())
        script = cal._code351(self.original(cfg), cfg, PINS, cal.template())
        for fault in (None, "hot", "order", "nvmlShutdown"):
            record, calls = synthetic(fault, rendered=script)
            self.assertEqual(calls[-1], "nvmlShutdown")
            self.assertEqual([record[k] for k in ("begin", "end", "lower", "upper")], [100, 300, 900, 1100])
            self.assertNotIn(PINS[0], json.dumps(record))
            if fault is None:
                cal._check351(record, cfg, SECOND)
            else:
                with self.assertRaises(ValueError):
                    cal._check351(record, cfg, SECOND)

    def test_bound_fragment_and_report(self):
        def read(name, pin):
            raw = (self.diag / name).read_bytes()
            self.assertEqual(sha256(raw).hexdigest(), pin)
            return raw
        raw = json.loads(read("calendar351.json",
                         "19d46ca2f6dce59d4e6e26964aba81e39784192b6842050ad1f8ce27ea6e4419"))["data"]
        sender = json.loads(read("sender.json",
                            "5d2db943b00905f0efeff5ac0bab635e176dcd1051ca6862cf114a4d233592ff"))
        script = read("calendar351.inc", "ec2f2f077441de6d45ef9a61539b70b3a9c43dd0687d0a64fe6bd5a162dfc734").decode()
        order = self.diag.parent / "ranks110.json"
        self.assertEqual(sha256(order.read_bytes()).hexdigest(),
                         "f53ae0e958301b273ce728a566e5d90d461f2f3a4f7ed8dec207fb3451972cdd")
        pinned = json.loads(order.read_bytes())["data"]
        self.assertTrue(pinned["boot"] == raw["boot"])
        cfg = dict(boot=pinned["boot"], instance=raw["instance"], physical_uuids=pinned["uuids"])
        original = self.original(cfg)
        fragment = cal.template()
        rendered = cal._code351(original, cfg, pinned["uuids"], fragment)
        compile(rendered, "<guest-copy-only>", "exec")
        self.assertTrue(fragment.replace("__BOUND_UUIDS__", repr(tuple(pinned["uuids"]))) in script)
        self.assertTrue(rendered[:rendered.index("addition_begin=")] == original[:original.index("print(json.dumps(")])
        self.assertEqual(rendered.count("nvmlInit_v2"), 1)
        # A diagnostic wrapper has extra status fields. Only project the shared schema offline.
        with self.assertRaises(ValueError):
            cal._check351(raw, cfg, sender["sender_ns"])
        projection = {k: v for k, v in raw.items() if k not in {"first", "last", "grant"}}
        cal._check351(projection, cfg, sender["sender_boot_end"]-sender["sender_boot_begin"])
        for src, ids, template in ((original, pinned["uuids"][::-1], fragment),
                                   (original+" ", pinned["uuids"], fragment),
                                   (original, pinned["uuids"], fragment+" ")):
            with self.assertRaises(ValueError):
                cal._code351(src, cfg, ids, template)
