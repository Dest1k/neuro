"""Paired CPU analysis and separation of the two SIGNALPASS1 runs."""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from experiments.gb202 import signal_pass as sp


class SignalPassTests(unittest.TestCase):
    def test_summary(self):
        report = sp.summarize(sp.archived())
        main = report["main"]
        first = main["first"]["total"]
        self.assertEqual((first["A"]["n"], first["B"]["p50"]), (8, 25172770.5))
        total = main["warm"]["total"]
        self.assertNotIn("signals", main["warm"])
        self.assertEqual([total[v]["over_5ms"] for v in "AB"], [312, 312])
        self.assertEqual([total[v]["p95"] for v in "AB"], [10781531, 10105128])
        self.assertEqual(
            (total["faster_pairs"], total["lower_p95_pairs"], total["faster_k"]),
            (2, 7, 155),
        )
        self.assertAlmostEqual(total["paired_pct"], 0.8817985655)
        self.assertEqual(total["paired_ns"], 59850.5)
        self.assertGreater(min(total["omit_one_pct"]), 0)
        self.assertLess(total["sum_pct"], 0)
        aux = report["aux"]["warm"]["signals"]
        self.assertEqual(
            (aux["A"]["n"], aux["faster_pairs"], aux["faster_k"]), (156, 4, 97)
        )
        self.assertAlmostEqual(aux["paired_pct"], -2.0896022189)

    def test_matched_positions_before_pairs(self):
        pairs = [([10, 100, 1000], [20, 110, 100]), ([1, 1, 1], [2, 2, 2])]
        effect = sp.compare(pairs, ["AB", "BA"])
        self.assertEqual(effect["by_order_pct"], {"AB": 10, "BA": 100})
        self.assertEqual(effect["paired_pct"], 55)
        self.assertEqual(effect["paired_ns"], 5.5)

    def test_incomplete_or_reordered_series(self):
        rows = sp.archived()
        for bad in (rows[:-1], rows + rows[:1], [rows[1], rows[0], *rows[2:]]):
            with self.assertRaises(ValueError):
                sp.summarize(bad)
        rows[1]["calls"].pop()
        with self.assertRaises(ValueError):
            sp.summarize(rows)

    def test_boundaries(self):
        self.assertEqual(sp.durations("aux", [90, 10, 5, 85])["other_build"], 10)
        for series, call in (
            ("main", [10, 10, 1, 3]),
            ("main", [False, 1]),
            ("main", [1, 0]),
            ("aux", [90, 10]),
            ("aux", [90, 10, 1, 91]),
            ("aux", [90, 10, 10, 9]),
        ):
            with self.assertRaises(ValueError):
                sp.durations(series, call)

    def test_capture_integrity(self):
        stream = b"fixture"
        times = [(60, 40, i * 105) for i in range(40)]
        text = b"row\n" * 82 + b"".join(
            f"signals {t + 1} {t + 59}\n".encode() for _, _, t in times
        )
        with (
            patch.object(sp, "STREAM", sp.sha256(stream).hexdigest()),
            patch.object(sp, "parse", return_value=times),
        ):
            self.assertEqual(
                sp.decode("aux", stream, text, 0, 4200)[0], [60, 40, 1, 59]
            )
            for data, body, end in (
                (stream + b"x", text, 4200),
                (stream, text, 4194),
                (stream, text.replace(b"1 59", b"1 61", 1), 4200),
                (stream, text + b"row\n", 4200),
            ):
                with self.assertRaises(ValueError):
                    sp.decode("aux", data, body, 0, end)


if __name__ == "__main__":
    unittest.main()
