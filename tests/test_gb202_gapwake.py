"""Replay the CPU wake capture and perturb copies without rerunning the benchmark."""

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from experiments.gb202.gapwake import analyze

ARCHIVE = ROOT / "docs" / "gb202-gap-wake-20261218"


class Wake(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.target = Path(tmp.name) / "results"
        self.data = Path(tmp.name) / "capture"
        shutil.copytree(ARCHIVE, self.data)

    def test_paired_results(self):
        stats, impact = analyze(self.data, self.target)
        pairs = stats["paired"]
        self.assertEqual(pairs["all"]["n"], 200)
        self.assertEqual(pairs["valid"]["n"], 195)
        self.assertEqual(pairs["all"]["strictly_earlier"], 200)
        self.assertEqual(pairs["all"]["finish_after"]["p50"], 1475752.5)
        self.assertEqual([pairs[str(k)]["n"] for k in range(200, 2601, 600)], [40] * 5)
        self.assertEqual(impact["completion_definitely_earlier"], 199)
        self.assertEqual(impact["completion_definitely_later"], 0)
        self.assertEqual(impact["count_slower_from_ack"], 4)
        self.assertEqual(impact["slow_from_ack_by_target_us"]["2600"], 4)
        self.assertEqual(impact["hold_definitely_slower"], 41)
        self.assertEqual(impact["hold_slower_after_write"], 71)
        self.assertEqual(stats["wake"]["all"]["exit_before_poll"], 187)
        self.assertEqual(stats["base"]["all"]["exit_before_poll"], 0)
        self.assertEqual(stats["after_hup_sleeps"], 45)
        for key, cpu, stop in (("base", 101.36, 2422704), ("wake", 176.21, 4009307)):
            self.assertAlmostEqual(impact[key + "_cpu_ms_per_s"], cpu, places=2)
            self.assertEqual(stats[key]["hold"]["stop_ns"]["max"], stop)

    def reject(self):
        with self.assertRaises((ValueError, AssertionError, StopIteration)):
            analyze(self.data, self.target)
        self.assertFalse(self.target.exists())

    def change(self, tag, field, value):
        path = self.data / "raw" / "0-wake-cycle.txt"
        rows = path.read_text().splitlines()
        idx = next(i for i, row in enumerate(rows) if row.startswith(tag + " "))
        parts = rows[idx].split()
        parts[field] = value
        rows[idx] = " ".join(parts)
        path.write_text("\n".join(rows) + "\n")
        self.reject()

    def test_wrong_ack_generation(self):
        self.change("NDRAIN2", 8, "f" * 32)

    def test_wrong_prior_completion(self):
        self.change("NRESUME1", 4, "1")

    def test_lost_grid(self):
        self.change("NDRAIN2 3", 7, "0")

    def test_phase_swap(self):
        self.change("attempt", 2, "800")

    def test_broken_poll_origin(self):
        self.change("attempt", 3, "0")

    def test_admit_before_grant(self):
        self.change("attempt", 6, "0")

    def test_escaped_run(self):
        self.change("write", 1, "0")

    def test_impossible_cpu(self):
        self.change("group", 6, "99999999999")

    def test_missing_lf(self):
        path = self.data / "raw" / "1-wake-cycle.txt"
        path.write_bytes(path.read_bytes()[:-1])
        self.reject()

    def test_wrong_order(self):
        path = self.data / "raw" / "order.tsv"
        rows = path.read_text().splitlines(keepends=True)
        rows[1], rows[2] = rows[2], rows[1]
        path.write_text("".join(rows))
        self.reject()

    def test_false_resume_in_control(self):
        path = self.data / "checks" / "wake-controls.txt"
        with path.open("a") as out:
            out.write("NRESUME1 2 6 5 0\n")
        self.reject()

    def test_repeat_poll_after_hup(self):
        path = self.data / "checks" / "eof-syscalls.txt"
        lines = path.read_text().splitlines(keepends=True)
        idx = next(i for i, row in enumerate(lines) if "POLLHUP" in row)
        lines.insert(idx + 1, lines[idx].split()[0] + " ppoll(...)\n")
        path.write_text("".join(lines))
        self.reject()

    def test_missing_closure(self):
        path = self.data / "raw" / "0-wake-eof.txt"
        path.write_bytes(b"".join(path.read_bytes().splitlines(keepends=True)[:-1]))
        self.reject()


if __name__ == "__main__":
    unittest.main()
