"""Offline diagnostic tests. No worker, GPU or model is started."""
from pathlib import Path
import runpy
import unittest

here = Path(__file__).resolve().parent
sample = runpy.run_path(str(here / "sample.py"))
active = sample["active_progress"]


class Progress(unittest.TestCase):
    def test_interval(self):
        # Rising before completion, then one new observation. Wait for two.
        rows = [(10, 0, 1000), (20, 1, 1000), (30, 2, 1000), (40, 4, 1000)]
        resumes = {1: (1, 3), 5: (20, 30)}
        self.assertFalse(active(rows, {}, 4, 6, 50))
        self.assertFalse(active(rows, resumes, 4, 6, 40))
        self.assertTrue(active(rows, resumes, 4, 6, 41))
        self.assertFalse(active(rows, resumes, 6, 7, 41))
        self.assertFalse(active(rows[:3] + [(40, 2, 1000)], resumes, 4, 6, 41))
        self.assertFalse(active(rows[:3] + [(40, 4, 0)], resumes, 4, 6, 41))
        with self.assertRaises(ValueError):
            active(rows, resumes, 1, 6, 41)


class Thermal(unittest.TestCase):
    def test_capture(self):
        board = '''def validate(cards, mode):
    for i, (free, temp, flags, pids, mw, util) in enumerate(cards):
        try:
            _need(0 < temp < 92 and not flags and (mode != "stock" or temp <= 90), "thermal", gpu=i)
        except RuntimeError as exc:
            exc.checked_phase = mode
            raise
'''
        fault = (here.parent / "live19" / "first_fault.py").read_text()
        new, fault = sample["instrument"](board, fault)
        self.assertEqual(new.split("except RuntimeError")[0], board.split("except RuntimeError")[0])

        def need(ok, code, **data):
            if not ok:
                exc = RuntimeError(code)
                exc.details = data
                raise exc

        ns = {"_need": need}
        exec(new, ns)
        exec(fault, ns)
        for temp, flags, fail in ((90, 0, False), (0, 0, True), (91, 0, True),
                                  (70, 32, True), (70, 64, True), (91, 96, True)):
            cards = [(5000, 65, 0, (), 100, 20), (5000, temp, flags, (), 100, 20)]
            if not fail:
                ns["validate"](cards, "stock")
                continue
            with self.assertRaises(RuntimeError) as error:
                ns["validate"](cards, "stock")
            exc = error.exception
            sink = ns["FirstFault"]()
            sink.record(exc, exc.checked_phase, **exc.details)
            with self.assertRaises(ns["Fault"]) as raised:
                sink.check()
            self.assertEqual(raised.exception.mismatch["first"],
                             dict(code="thermal", phase="stock", gpu=1, temp_c=temp, thermal_flags=flags))


if __name__ == "__main__":
    unittest.main()
