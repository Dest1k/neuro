"""Check CPU probe accounting without starting the C++ fixture."""
from pathlib import Path
import runpy
import unittest

validate = runpy.run_path(str(Path(__file__).with_name("measure.py")))["validate"]


def quiet():
    return dict(variant="quiet", attempts=4096, series=64, last_index=63,
                drops=0, commands=1, control_calls=4096, read_actual=1,
                read_zero=4096, control_ns=8192, total_ns=65536,
                median_control_ns=2, p95_control_ns=3,
                events="NDRAIN2 1 extra\nNRESUME1 2 extra\n")


class PipeCost(unittest.TestCase):
    def test_record_startup(self):
        row = validate(quiet(), "quiet", True)
        self.assertEqual(row["startup_events"], ["NDRAIN2 1", "NRESUME1 2"])
        self.assertNotIn("events", row)

    def test_outer_only(self):
        with self.assertRaises(ValueError):
            validate(quiet(), "quiet", False)
        row = dict(quiet(), control_ns=0, median_control_ns=0, p95_control_ns=0)
        self.assertIsNone(validate(row, "quiet", False)["control_ns"])

    def test_periodic_needs_real_reads(self):
        row = dict(quiet(), variant="periodic", commands=64,
                   events="NDRAIN2 1\nNRESUME1 3\n")
        with self.assertRaises(ValueError):
            validate(row, "periodic", True)
        self.assertEqual(validate(dict(row, read_actual=64), "periodic", True)["read_actual"], 64)

    def test_reject_incomplete_or_wrong_stream(self):
        for field, value in (("variant", "base"), ("attempts", 4095), ("series", 63),
                             ("last_index", 62), ("read_zero", 4095), ("commands", 2),
                             ("read_actual", True), ("drops", 1), ("control_calls", 4097),
                             ("control_ns", 65537), ("events", "NDRAIN2 1\n"),
                             ("events", "NRESUME1 2\nNDRAIN2 1\n")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate(dict(quiet(), **{field: value}), "quiet", True)


if __name__ == "__main__":
    unittest.main()
