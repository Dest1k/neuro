"""Regression cases for the offline CSV reader. No probe or service required."""

import csv
import runpy
import tempfile
import unittest
from pathlib import Path

reader = runpy.run_path(str(Path(__file__).with_name("measure.py")))
load_rows = reader["load_rows"]


def fixture(mode):
    rows = []
    for offset in range(128):
        series, index = divmod(offset, 64)
        kind = "steady" if index else ("cold" if not series else "rollover")
        row = dict.fromkeys(reader["TIMING_FIELDS"] + reader["COUNT_FIELDS"], 0)
        row.update(run="trial", mode=mode, series=series, index=index, kind=kind, duplicates=1,
                   total_ns=100, row_calls=1, job_key_calls=1, derive_calls=1,
                   result="a" * 64, cache_a="b" * 64, cache_b="" if index else "c" * 64)
        if kind == "cold":
            row.update(from_cvs_calls=1, b_pairs_calls=1, b_fuse_calls=5120)
        elif kind == "rollover":
            reset = mode == "zerocv"
            row.update(digest_calls=1, dirty=260, rehashed=4 if reset else 256,
                       from_cvs_calls=int(reset), from_cvs_ns=15 if reset else 0, digest_ns=20)
        else:
            row.update(digest_calls=1, dirty=4, rehashed=4)
        rows.append(row)
    return rows


class Readback(unittest.TestCase):
    def read(self, rows, mode, series=2):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "trial" / "samples.csv"
            path.parent.mkdir()
            with path.open("w", newline="") as out:
                writer = csv.DictWriter(out, fieldnames=rows[0].keys())
                writer.writeheader()
                writer.writerows(rows)
            return load_rows(path, mode, series)

    def test_order_and_cache_evidence(self):
        for mode in ("baseline", "zerocv"):
            self.assertEqual(self.read(fixture(mode), mode), fixture(mode))
            for offset, field, value in (
                    (1, "index", 2), (64, "series", 0), (3, "run", "foreign"),
                    (1, "result", ""), (2, "cache_a", "b" * 63), (0, "cache_b", ""),
                    (64, "cache_b", "d" * 64), (12, "duplicates", 2),
                    (64, "rehashed", 5), (64, "from_cvs_ns", 30),
                    (2, "total_ns", -1), (64, "b_pairs_calls", 1)):
                rows = fixture(mode)
                rows[offset][field] = value
                with self.subTest(mode=mode, field=field), self.assertRaises(RuntimeError):
                    self.read(rows, mode)

    def test_repeated_row_instead_of_missing_row(self):
        for mode in ("baseline", "zerocv"):
            rows = fixture(mode)
            rows[5] = rows[4]
            with self.assertRaises(RuntimeError):
                self.read(rows, mode)

    def test_single_series_has_no_rollover(self):
        with self.assertRaises(RuntimeError):
            self.read(fixture("baseline")[:64], "baseline", 1)


if __name__ == "__main__":
    unittest.main()
