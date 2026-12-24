# SPDX-License-Identifier: MIT
"""Compile a pinned offline candidate, execute only the pure audit helpers."""
import ast
from hashlib import sha256
import marshal
import os
from pathlib import Path
import re
import sys
import time
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools import fleet_drain
from tools.experiments.gb202.window238 import select336

SOURCE = os.environ.get("WINDOW238_B64_SOURCE")
DIGEST = "e902bd7575c64ba440111959e41feff68c1cbd9f5d7dbd4180e9b1a40232ae7d"


@unittest.skipUnless(SOURCE, "provide original B64 worker source")
class Worker336(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = Path(SOURCE).read_bytes().decode()
        cls.reader = Path(fleet_drain.__file__).read_bytes().decode()
        candidate = select336.worker(cls.raw, cls.reader)
        if sha256(candidate.encode()).hexdigest() != DIGEST:
            raise ValueError("candidate changed")
        # No worker instances, imports from the kit, file I/O or device access.
        tree = ast.parse(candidate)
        tree.body = [n for n in tree.body if getattr(n, "name", "") in
                     {"service_input", "service_reader", "Meter326", "frozen", "refresh291", "extend"}]
        ns = dict(time=time, re=re, marshal=marshal, SimpleNamespace=SimpleNamespace,
                  _MARKER=select336._MARKER)
        exec(compile(tree, "<audit helpers>", "exec"), ns)
        cls.helpers = SimpleNamespace(**ns)

    def test_pins(self):
        for raw, reader in [(self.raw + " ", self.reader), (self.raw, self.reader + " ")]:
            with self.assertRaises(ValueError):
                select336.worker(raw, reader)

    def test_only_service_uses_projection(self):
        calls = []
        raw = b"NPROG1 1 0 0\nNDRAIN1 1 2 0 0 0 3\nNPROG1 5 0 0\n"

        def service(data, commands, **kw):
            calls.append(data)
            return fleet_drain._record_bytes(data, commands, **kw)

        ns = dict(_commands=lambda: {1: (1, 2, 0)}, _read_output=lambda: raw,
                  _record_bytes=service, _progress=lambda data, _: calls.append(data))
        exec("def check():\n    data = _read_output()\n    events = _record_bytes(data, _commands(),"
             " generation=None)\n    _progress(data, {})\n    return events", ns)
        meter = self.helpers.Meter326(1)
        meter.start()
        view = meter.view(SimpleNamespace(_audit=ns["check"], FleetGeometry=None))
        self.assertEqual(view._audit(), ({1: [2, 0, 0, 0, 3]}, {}))
        self.assertEqual(calls, [b"NDRAIN1 1 2 0 0 0 3\n", raw])
        self.assertIs(ns["_record_bytes"], service)
        self.assertEqual([x[0] for x in meter.spans[0]], [1, 9, 3, -3, 2, -2, 4, -4, 5, -5, -9])

    def test_double337_mutation_while_reading(self):
        # Synthetic writer, not a claim about a race during PAIR329.
        doc = dict(devices=list(range(4)), drain_generations=dict.fromkeys("0123", "mock"),
                   phases=[dict(name="warm_hold", last_ns=1)], version=0)
        prefix = b"NPROG1 1 0 0\n"
        captured = dict.fromkeys("0123", (prefix, 1, []))
        checkpoint = self.helpers.frozen(doc), captured

        def read(path):
            if path.parent.name == "3":
                doc["version"] = 1
            return prefix
        audit = SimpleNamespace(_read_output=read, FleetGeometry=None, _progress=self.fail, _audit=self.fail)
        meter = self.helpers.Meter326(1)
        meter.start()
        with self.assertRaisesRegex(ValueError, "changed resume evidence"):
            self.helpers.refresh291(Path("."), doc, 2, checkpoint, audit, meter)
        self.assertEqual(doc["phases"][0]["last_ns"], 1)
        self.assertEqual(sum(tag == 6 for tag, _, _ in meter.spans[0]), 2)


if __name__ == "__main__":
    unittest.main()
