"""Feed the actual panel CLI into the offline reader. Worker and network are mocked."""

import hashlib
import io
import json
import sys
import tempfile
import unittest
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "tools")]
import test_bench_panel_rate as panels
from experiments.gb202 import geo1_rates as rates

MODES = "BCTTCB"
COUNTS = ((1040, 940, 828, 800, 900, 1000), (864, 970, 866, 848, 960, 934))
HASHES = tuple(hashlib.sha256(s).hexdigest() for s in (b"off", b"on"))


def trace(attempts):
    # Enumerate indices independently of the closed-form NSTEP checks.
    keys = [4 * int(i % 61 == 0) + int(i % 64 == 0) for i in range(attempts - 256)]
    records = []
    for key, count in sorted(Counter(keys).items()):
        gaps = count - int(key == keys[-1])
        host = (1, 2, 3, 400, 90000, 6, 7)
        device = (100, 60000, 300, 200, 0) if key & 4 else (0,) * 5
        issue = (200, 50, 100, 100, 40000)
        fields = [
            key,
            count,
            *(v * count for v in host),
            gaps,
            gaps * 1300,
            *(v * count for v in device + issue),
        ]
        records.append("NSTEP2 " + " ".join(map(str, fields)))
    return ("\n".join(records) + "\n").encode()


def panel_report(side, mode, attempts):
    panel = panels.PanelTests()
    try:
        panel.setUp()
        exe = panel.work / "synthetic"
        exe.write_bytes(b"on" if side else b"off")
        panel.rate_attempts = attempts
        flags = ["--batch"] if mode == "B" else ["--controlled", "--pipe"]
        if mode == "T":
            flags.append("--attempt-timing")
            panel.extra_output = trace(attempts)
        shape = "--experimental-gb202geo1" if side else "--compact"
        with patch.object(
            panels.rate.time, "perf_counter", side_effect=[10.0, 16.0 + side * 0.1]
        ):
            return panel.run_cli(
                panels.rate,
                "--miner",
                exe,
                "--expected-sha256",
                HASHES[side],
                shape,
                "--seconds",
                6,
                "--warmup",
                2,
                *flags,
            )
    finally:
        panel.doCleanups()


class GeoRateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.series = [
            [
                json.dumps(panel_report(side, mode, n))
                for mode, n in zip(MODES, counts, strict=True)
            ]
            for side, counts in enumerate(COUNTS)
        ]

    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.paths = []
        for side, inputs in enumerate(self.series):
            paths = [self.work / f"{side}-{i}.json" for i in range(6)]
            for path, data in zip(paths, inputs, strict=True):
                path.write_text(data)
            self.paths.append(paths)

    def analyze(self):
        return rates.analyze(*self.paths, *HASHES)

    def reject(self, edits):
        # Every mutation starts from the original output, even within a test.
        for side, pos, edit in edits:
            path = self.paths[side][pos]
            original = self.series[side][pos]
            with self.subTest(
                side=side, position=pos, line=edit.__code__.co_firstlineno
            ):
                data = json.loads(original)
                edit(data, data["samples"][0])
                path.write_text(json.dumps(data))
                try:
                    with self.assertRaises(rates.RateError):
                        self.analyze()
                finally:
                    path.write_text(original)

    def test_real_panel_contract_and_both_directions(self):
        result = self.analyze()
        self.assertTrue(result["passed"])
        self.assertAlmostEqual(result["work_per_attempt"]["on_off"], 47 / 40)
        self.assertEqual(result["scope"]["chronology"], "not_established")
        self.assertEqual(len(result["halves"]), 2)
        for half, (b, c, t) in zip(
            result["halves"], [(0, 1, 2), (5, 4, 3)], strict=True
        ):
            for window in ("wall", "steady"):
                for side, key in enumerate(("baseline", "candidate")):
                    n = COUNTS[side]
                    self.assertAlmostEqual(half["C_over_B"][key][window], n[c] / n[b])
                    self.assertAlmostEqual(half["T_over_C"][key][window], n[t] / n[c])
                for mode, i in zip("BCT", (b, c, t), strict=True):
                    expected = COUNTS[1][i] / COUNTS[0][i] * 47 / 40
                    if window == "wall":
                        expected *= 6 / 6.1
                    self.assertAlmostEqual(
                        half["ON_OFF"][mode][window]["on_off"], expected
                    )
        for side, key in enumerate(("baseline", "candidate")):
            reports = result[key]["reports"]
            self.assertEqual("".join(item["mode"] for item in reports), MODES)
            self.assertEqual(
                reports[2]["nstep_after_attempt_warmup"]["measured"],
                COUNTS[side][2] - 256,
            )
            for path, item in zip(self.paths[side], reports, strict=True):
                self.assertEqual(
                    item["sha256"], hashlib.sha256(path.read_bytes()).hexdigest()
                )

    def test_geometry_mode_and_sha(self):
        with self.assertRaises(rates.RateError):
            rates.analyze(*self.paths, HASHES[0], HASHES[0])
        self.reject(
            [
                (0, 0, lambda r, s: s.update(profile_rows=1536, profile_cols=5120)),
                (1, 0, lambda r, s: s.update(profile_cols=5120)),
                (0, 0, lambda r, s: r.update(executable_sha256="0" * 64)),
                (0, 0, lambda r, s: s.update(rows=1536.0)),
                (1, 0, lambda r, s: r.update(device=False)),
                (1, 0, lambda r, s: s.update(pipe_sequence=20)),
                (0, 1, lambda r, s: s.update(pipe=False)),
                (1, 2, lambda r, s: s.update(pipe_sequence=1)),
                (0, 1, lambda r, s: r.update(batch=True)),
                (0, 4, lambda r, s: s.update(independent_shape_proof=True)),
                (1, 5, lambda r, s: r["samples"].append(s)),
            ]
        )
        self.paths[0][0], self.paths[0][1] = self.paths[0][1], self.paths[0][0]
        with self.assertRaises(rates.RateError):
            self.analyze()
        with self.assertRaises(rates.RateError):
            rates.analyze(self.paths[1][:-1], self.paths[0], *HASHES)

    def test_nstep_records_and_aggregates(self):
        def unexpected_hit(_report, sample):
            lines = sample["nstep_lines"]
            # Records and summary agree, but this fixture must not have a winner.
            lines[0] = lines[0].replace("NSTEP2 0 ", "NSTEP2 2 ")
            sample["timing"] = rates.timings(
                "\n".join(lines).encode(), sample["attempts"]
            )

        self.reject(
            [
                (1, 2, lambda r, s: s.pop("timing")),
                (0, 3, lambda r, s: s.pop("nstep_lines")),
                (0, 1, lambda r, s: s.update(nstep_lines=[])),
                (0, 2, lambda r, s: s["nstep_lines"].append(s["nstep_lines"][0])),
                (
                    1,
                    3,
                    lambda r, s: s.update(nstep_lines=["\n".join(s["nstep_lines"])]),
                ),
                (1, 3, lambda r, s: s["timing"].update(measured=1)),
                (
                    0,
                    2,
                    lambda r, s: s["timing"]["groups"][0]["mean_issue_us"].pop(
                        "sync_index"
                    ),
                ),
                (0, 3, lambda r, s: s["timing"]["groups"][0].update(gap_count=0)),
                (0, 2, lambda r, s: s["timing"]["groups"][0].update(hit=0)),
                (
                    1,
                    2,
                    lambda r, s: s["timing"]["groups"].append(s["timing"]["groups"][0]),
                ),
                (1, 2, unexpected_hit),
            ]
        )

    def test_summary_cannot_validate_an_impossible_last_gap(self):
        def move_gap(_report, sample):
            lines = sample["nstep_lines"]
            # Keep the total but move the missing gap from the last group to another.
            for index, change in ((0, 1), (1, -1)):
                fields = lines[index].split()
                gaps = int(fields[10]) + change
                fields[10:12] = [str(gaps), str(gaps * 1300)]
                lines[index] = " ".join(fields)
            sample["timing"] = rates.timings(
                "\n".join(lines).encode(), sample["attempts"]
            )

        self.reject([(0, 2, move_gap)])

    def test_timing_must_extend_beyond_warmup(self):
        with self.assertRaises(ValueError):
            rates.profile({"nstep_lines": ["NSTEP2 0 1"]}, 256, 6)

    def test_wall_steady_and_counters(self):
        def excess(_report, sample):
            t = sample["steady"]
            count = sample["attempts"] + 1
            tiles = count * sample["expected_tiles_per_attempt"]
            t.update(
                attempts=count,
                checked_tiles=tiles,
                th_s=tiles * 524288 / 1e12 / t["seconds"],
            )

        self.reject(
            [
                (0, 0, lambda r, s: s.update(checked_tiles=1)),
                (0, 1, lambda r, s: s["steady"].update(warmup_seconds=3)),
                (1, 1, lambda r, s: s["steady"].update(samples=2)),
                (1, 2, lambda r, s: s["steady"].update(start_s=1.5, end_s=5.4)),
                (0, 0, lambda r, s: s.update(th_s=0)),
                (1, 1, lambda r, s: s.update(attempts_s=0)),
                (1, 1, lambda r, s: s.update(configured_th_s=1)),
                (0, 0, lambda r, s: r.update(median_wall_th_s={"5120": 1})),
                (
                    1,
                    2,
                    lambda r, s: s.update(rolling_samples=[{"clock": "unverified"}]),
                ),
                (1, 3, excess),
            ]
        )

    def test_duplicate_inputs_metadata_and_keys(self):
        path = self.paths[0][5]
        for extra in ({}, {"ignored": "other"}):
            path.write_text(json.dumps(dict(json.loads(self.series[0][0]), **extra)))
            with self.assertRaisesRegex(rates.RateError, "duplicate"):
                self.analyze()
        path.write_text('{"device":0,' + self.series[0][5][1:])
        with self.assertRaisesRegex(rates.RateError, "duplicate JSON key"):
            self.analyze()
        path.unlink()
        with self.assertRaises(rates.RateError):
            self.analyze()

    def test_cli_and_evidence_preservation(self):
        argv = [
            "geo1_rates.py",
            "--baseline",
            *map(str, self.paths[0]),
            "--candidate",
            *map(str, self.paths[1]),
            "--baseline-sha",
            HASHES[0],
            "--candidate-sha",
            HASHES[1],
        ]
        with patch.object(sys, "argv", argv), redirect_stdout(io.StringIO()) as out:
            self.assertEqual(rates.main(), 0)
        self.assertEqual(json.loads(out.getvalue()), self.analyze())
        path = self.paths[0][0]
        with (
            patch.object(sys, "argv", argv + ["--output", str(path)]),
            redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(rates.main(), 1)
        self.assertEqual(path.read_text(), self.series[0][0])
        path.write_text("{}")
        with patch.object(sys, "argv", argv), redirect_stdout(io.StringIO()) as out:
            self.assertEqual(rates.main(), 1)
        self.assertFalse(json.loads(out.getvalue())["passed"])


if __name__ == "__main__":
    unittest.main()
