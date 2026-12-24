# SPDX-License-Identifier: MIT
"""No submission, execution of packaged workers or device access."""
import ast
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import meter326 as m

PAIR = os.environ.get('WINDOW238_PAIR318')


def trace():
    def events(pattern):
        return [[tag, i * 5, i * 2] for i, tag in enumerate(pattern)]

    meters, fences = [], []
    for epoch in (1, 2):
        tap = m.Meter326(epoch)
        tap.spans = [events(m.PAUSE), events(m.STILL)]
        tap.rows = [[epoch, r, 100*epoch, 100*epoch+13, 1, 1, 2] for r in range(4)]
        meters.append(tap)
        fences.append(dict(epoch=epoch, pause=list(range(0, 10000, 1000)), still=list(range(0, 8000, 1000))))
    return dict(finished=True, fast291=[[1, True], [2, True]], probe288=dict(fences=fences)), meters


class Trace(unittest.TestCase):
    def test_decoded(self):
        report, meters = trace()
        original = deepcopy(report)
        doc = m.attach326(report, meters)
        self.assertIsNot(doc, report)
        self.assertEqual(original, report)
        counts, timings = m.analyze(json.loads(json.dumps(doc)))
        self.assertEqual(counts, ((400, 452, 800, 52, 4, 4, 8), (800, 852, 1600, 52, 4, 4, 8)))
        for epoch in timings:
            for stage, pattern in zip(epoch, (m.PAUSE, m.STILL), strict=True):
                self.assertEqual(sum(r[2] for r in stage), 5*(len(pattern)-1))
                self.assertEqual(sum(r[3] for r in stage), 2*(len(pattern)-1))

    def test_abstain(self):
        report, meters = trace()
        for d in (dict(report, audit326=None), dict(report, audit326=False)):
            self.assertIs(m.attach326(d, meters), d)
        meters[0].rows *= 2048
        self.assertIs(m.attach326(report, meters), report)
        with self.assertRaises(ValueError):
            m.analyze(report)

    def test_no_partial_or_fallback(self):
        for path, replacement in [
                (['audit326', 0], True), (['finished'], 1),
                (['fast291', 0, 1], False), (['fast291', 0, 0], True),
                (['probe288', 'fences', 0, 'pause', 8], 7001),
                (['probe288', 'fences', 1, 'epoch'], 1),
                (['audit326', 1, 0, 1, 0, 2, 0], 4),
                (['audit326', 1, 0, 1, 1, 1, 1], -1),
                (['audit326', 1, 1, 2, 1, 3], 10),
                (['audit326', 1, 0, 2], []), (['audit326', 1, 1, 1], [])]:
            with self.subTest(path=path):
                data = obj = m.attach326(*trace())
                for key in path[:-1]:
                    obj = obj[key]
                obj[path[-1]] = replacement
                with self.assertRaises(ValueError):
                    m.analyze(data)

    def test_private_view_and_exception(self):
        def step(value):
            if value is None:
                raise RuntimeError('refused')
            return value

        ns = dict.fromkeys(('_commands', '_read_output', '_record_bytes', '_progress'), step)
        exec('def audit(value, *, capture=None):\n'
             '    return _progress(_record_bytes(_read_output(_commands(value)))), capture', ns)
        api = SimpleNamespace(_audit=ns['audit'], FleetGeometry=None)
        tap = m.Meter326(1)
        tap.start()
        view = tap.view(api)
        self.assertEqual(view._audit(4, capture=1), (4, 1))
        with self.assertRaisesRegex(RuntimeError, 'refused'):
            view._audit(None)
        tap.mark(-1)
        self.assertIs(ns['_read_output'], step)
        before = deepcopy(tap.spans)
        self.assertEqual(api._audit(9), (9, None))
        self.assertEqual(before, tap.spans)
        self.assertEqual([x[0] for x in before[0]],
                         [1, 9, 2, -2, 3, -3, 4, -4, 5, -5, -9, 9, 2, -2, -9, -1])
        m.selftime(tuple(map(tuple, before[0])))

    def test_pins(self):
        for bad in (b'', b'worker = "a"'):
            with self.assertRaises(ValueError):
                m.sizing(bad)
            with self.assertRaises(ValueError):
                m.worker(bad.decode())

    @unittest.skipUnless(PAIR, 'provide WINDOW238_PAIR318')
    def test_reference_sizes(self):
        stats = m.sizing((Path(PAIR) / 'b63-ready.inc').read_bytes())
        self.assertEqual(stats, dict(worker=52102, raw=153153, bz2=34243, b85=42804,
                                    fixed_header_ready=54644, spare=5355, fits=True,
                                    sha256='e7a493775a6da345296e4b9afd99d014dc6262f6d22d427328d9c5671a07a6ce'))

    @unittest.skipUnless(PAIR, 'provide WINDOW238_PAIR318')
    def test_abort_untouched(self):
        original = (Path(PAIR).parent / 'b63/preserved/worker25.py').read_text()
        variant = m.worker(original)
        self.assertEqual(variant.count('attach326(self.report,'), 1)
        self.assertEqual(variant.count("save(self.root/'result.json',"), 2)
        for name in ('abort', 'save', 'frozen', '_evidence'):
            def method(text):
                f, = [n for n in ast.walk(ast.parse(text)) if isinstance(n, ast.FunctionDef) and n.name == name]
                return ast.dump(f)
            self.assertEqual(method(original), method(variant))


if __name__ == '__main__':
    unittest.main()
