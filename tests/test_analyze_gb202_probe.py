"""Synthetic gb202_probe output only. No CUDA, hardware measurements or miner runs."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import analyze_gb202_probe as probe


CASES = [(1536, 5120, 480, 0x21C29048), (1536, 5888, 552, 0x87D9D309),
         (1536, 6016, 564, 0x244A3FB5), (1536, 6144, 576, 0x64705143),
         (3072, 6016, 1128, 0xDB0A1A53)]
FULL, LAST = "transcript", "mma_final_xor"


def synthetic(pairs=3, *, cases=CASES):
    rows = [dict(type="cpu", m=m, n=n, ctas=c, mac_per_panel=m*n*4096, fingerprint=f)
            for m, n, c, f in cases]
    rows.append(dict(type="device", ordinal=7, name="synthetic-private-device", pci_bus_id="0000:be:00.0",
                     sm_count=188, cuda_driver_api=13000, cuda_runtime=13000))
    for mode, active in ((FULL, 3), (LAST, 2)):
        rows.append(dict(type="kernel", variant=mode, threads_per_cta=128, num_regs=166,
                         shared_bytes=32784, local_bytes=0, binary_version=120, ptx_version=120,
                         max_cta_per_sm=active, capacity_ctas=188*active))
    for m, n, _, _ in cases:
        rows.append(dict(type="verified", m=m, n=n, transcript_words=m*n//4,
                         final_xor_words=m*n//128, sampled_cells=384))

    start = 1_800_000_000_000_000_000
    order = list(cases)
    for pair in range(pairs):
        modes = (FULL, LAST) if pair % 2 else (LAST, FULL)
        first = [(m, n, c, mode) for m, n, c, _ in order for mode in modes]
        for pos, (m, n, c, mode) in enumerate(first + first[::-1]):
            capacity = 564 if mode == FULL else 376
            # Change drift, mirror asymmetry and relative speed independently.
            scale = (1, 3, 10)[pair % 3]
            ratio = (0.5, 2, 4)[pair % 3] if n == 6016 else 1.0
            us = 100 * scale * (c / 480) / ratio * (1.25 if mode == FULL else 1)
            us *= 0.75 if pos < len(first) else 1.25
            ms = us * 16 / 1000
            end = start + int(ms * 1e6) + 1000
            rows.append(dict(type="sample", pair=pair, position=pos, variant=mode, m=m, n=n, k=4096,
                             ctas=c, waves=(c+capacity-1)//capacity, last_wave_ctas=c % capacity or capacity,
                             start_unix_ns=start, end_unix_ns=end, reps=16, event_ms=ms,
                             us_per_panel=us, mac_per_panel=m*n*4096,
                             nominal_tmac_s=float(format(m*n*4096 / (us*1e6), ".12g"))))
            start = end + 1000
        order.append(order.pop(0))
    rows.append(dict(type="complete", samples=4*len(cases)*pairs, gpu_observed=True))
    return rows


def stream(rows):
    return io.BytesIO(b"".join(json.dumps(r).encode() + b"\n" for r in rows))


def synthetic_pair(first, second, pairs, cases):
    rows = synthetic(pairs, cases=cases)
    for row in rows:
        if row["type"] == "verified":
            del row["final_xor_words"]
            row["second_transcript_words"] = row["transcript_words"]
        if "variant" in row:
            row["variant"] = {FULL: first, LAST: second}[row["variant"]]
        if row["type"] == "sample" and (row["pair"], row["variant"]) in ((1, second), (2, first)):
            row["event_ms"] /= 2
            row["us_per_panel"] /= 2
            row["nominal_tmac_s"] *= 2
    return rows


def synthetic_ptxas(pairs=3, *, cases=CASES):
    return synthetic_pair("ptxas_o3", "ptxas_o1", pairs, cases)


def synthetic_stripe(pairs=3, *, cases=CASES):
    return synthetic_pair("stripe2", "stripe3", pairs, cases)


def analyze(rows, pairs=3, reps=16, sms=188):
    return probe.analyze(stream(rows), pairs=pairs, reps=reps, sms=sms)


class AnalysisTests(unittest.TestCase):
    def test_stripe_cli_full_and_single_panels(self):
        for cases in (CASES, *([case] for case in CASES)):
            shape = "all" if cases == CASES else f"{cases[0][0]}x{cases[0][1]}"
            output = io.StringIO()
            with self.subTest(shape=shape), redirect_stdout(output), \
                    patch.object(Path, "open", return_value=stream(synthetic_stripe(cases=cases))):
                status = probe.main(["synthetic", "--pairs", "3", "--reps", "16", "--sms", "188",
                                     "--shape", shape, "--stripe-pair"])
                self.assertEqual(status, 0)
                report = json.loads(output.getvalue())
                self.assertEqual(list(report["kernels"]), ["stripe2", "stripe3"])
                self.assertEqual(report["samples"], len(cases) * 12)
                self.assertEqual([p["ctas"] for p in report["shapes"]], [c[2] for c in cases])
                for panel in report["shapes"]:
                    self.assertNotIn("transcript_time_overhead_pct", panel)
                    self.assertNotIn("ptxas_o1_speedup_vs_o3_pct", panel)
                    speedup = panel["stripe3_speedup_vs_stripe2_pct"]
                    for key, value in dict(median=25, mad=62.5, min=-37.5, max=150).items():
                        self.assertAlmostEqual(speedup[key], value)
                    for metrics in panel["variants"].values():
                        self.assertEqual("rate_ratio_to_1536x5120" in metrics, shape == "all")
                if shape == "all":
                    self.assertEqual(report["shapes"][0]["mirrored_us_per_panel"],
                                     {"stripe2": [125, 375, 625], "stripe3": [100, 150, 1000]})

    def test_stripe_rejects_mixed_incomplete_or_wrong_plan(self):
        rows = synthetic_stripe(cases=[CASES[2]])
        options = dict(pairs=3, reps=16, sms=188, stripe_pair=True, shape="1536x6016")
        for bad in (rows[:-1], rows[:-2] + rows[-1:], rows + rows, synthetic_stripe(),
                    synthetic_stripe(cases=[CASES[4]]), synthetic_ptxas(cases=[CASES[2]])):
            with self.assertRaises(ValueError):
                probe.analyze(stream(bad), **options)
        for index, field, value in ((2, "variant", "stripe3"), (3, "variant", "ptxas_o1"),
                                    (4, "transcript_words", 1), (4, "second_transcript_words", 1),
                                    (4, "final_xor_words", 72192), (5, "variant", "stripe2"),
                                    (6, "variant", "ptxas_o3"), (-2, "waves", 1)):
            bad = rows.copy()
            bad[index] = dict(rows[index], **{field: value})
            with self.subTest(index=index, field=field), self.assertRaises(ValueError):
                probe.analyze(stream(bad), **options)
        for options in ({}, {"ptxas_pair": True}):
            with self.assertRaises(ValueError):
                probe.analyze(stream(synthetic_stripe()), pairs=3, reps=16, sms=188, **options)

    def test_paired_modes_are_exclusive_before_reading(self):
        options = dict(ptxas_pair=True, stripe_pair=True)
        data = stream(synthetic_stripe())
        with self.assertRaises(ValueError):
            probe.analyze(data, pairs=3, reps=16, sms=188, **options)
        self.assertEqual(data.tell(), 0)
        with self.assertRaises(ValueError):
            probe.summarize([], [], 3, 16, 188, {}, **options)
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as conflict:
            probe.main(["synthetic", "--pairs", "3", "--reps", "16", "--sms", "188",
                        "--ptxas-pair", "--stripe-pair"])
        self.assertEqual(conflict.exception.code, 2)

    def test_single_shape_mirrored_times_and_absolute_rates(self):
        for case in CASES:
            m, n, ctas, _ = case
            for paired in (False, True):
                with self.subTest(shape=(m, n), paired=paired):
                    rows = (synthetic_ptxas if paired else synthetic)(cases=[case])
                    result = probe.analyze(stream(rows), pairs=3, reps=16, sms=188,
                                           ptxas_pair=paired, shape=f"{m}x{n}")
                    self.assertEqual(result["samples"], 12)
                    panel, = result["shapes"]
                    self.assertEqual((panel["m"], panel["n"], panel["ctas"]), (m, n, ctas))
                    for metrics in panel["variants"].values():
                        self.assertNotIn("rate_ratio_to_1536x5120", metrics)
                    if paired:
                        speed = panel["ptxas_o1_speedup_vs_o3_pct"]
                        self.assertAlmostEqual(speed["median"], 25)
                        self.assertAlmostEqual(speed["min"], -37.5)
                        self.assertAlmostEqual(speed["max"], 150)
                    else:
                        self.assertAlmostEqual(panel["transcript_time_overhead_pct"]["median"], 25)
                    # The first visit is 25% fast, its mirror 25% slow.
                    variant = "ptxas_o3" if paired else FULL
                    initial = (250 if n == 6016 else 125) * (ctas / 480)
                    self.assertAlmostEqual(panel["mirrored_us_per_panel"][variant][0], initial)
                    metrics = panel["variants"][variant]
                    us = metrics["us_per_panel"]["median"]
                    self.assertGreater(us, 0)
                    self.assertAlmostEqual(metrics["kernel_tmac_s"]["median"], m*n*4096 / (us*1e6))

    def test_single_shape_requires_exact_plan_and_complete_pair(self):
        rows = synthetic_ptxas(cases=[CASES[2]])
        options = dict(pairs=3, reps=16, sms=188, ptxas_pair=True)
        with self.assertRaises(ValueError):
            probe.analyze(stream(rows), **options)  # Default still requires all five.
        bad_order = [dict(r) for r in rows]
        # Reverse the variant order while preserving position and clock checks.
        for i, j in ((5, 6), (7, 8)):
            for key in ("position", "start_unix_ns", "end_unix_ns"):
                bad_order[i][key], bad_order[j][key] = bad_order[j][key], bad_order[i][key]
            bad_order[i], bad_order[j] = bad_order[j], bad_order[i]
        for word in ("transcript_words", "second_transcript_words"):
            short = rows.copy()
            short[4] = dict(rows[4], **{word: rows[4][word] - 1})
            with self.subTest(word=word), self.assertRaises(ValueError):
                probe.analyze(stream(short), shape="1536x6016", **options)
        for reason, broken in (("missing complete", rows[:-1]), ("missing sample", rows[:-2] + rows[-1:]),
                               ("wrong order", bad_order), ("other shape", synthetic_ptxas(cases=[CASES[4]])),
                               ("extra shape", synthetic_ptxas()), ("concatenation", rows + rows)):
            with self.subTest(reason=reason), self.assertRaises(ValueError):
                probe.analyze(stream(broken), shape="1536x6016", **options)

    def test_cli_single_shape_ptxas(self):
        rows = synthetic_ptxas(10, cases=[CASES[-1]])
        for shape, status in (("3072x6016", 0), ("1536x6016", 1), ("all", 1)):
            output = io.StringIO()
            with patch.object(Path, "open", return_value=stream(rows)), redirect_stdout(output):
                code = probe.main(["synthetic", "--pairs", "10", "--reps", "16", "--sms", "188",
                                   "--shape", shape, "--ptxas-pair"])
            self.assertEqual(code, status)
            report = json.loads(output.getvalue())
            if status:
                self.assertEqual(set(report), {"error"})
            else:
                self.assertEqual(report["samples"], 40)
                self.assertEqual(report["shapes"][0]["ctas"], 1128)

    def test_ptxas_paired_speedup_and_regression(self):
        data = stream(synthetic_ptxas()).getvalue()
        output = io.StringIO()
        with patch.object(Path, "open", return_value=io.BytesIO(data)), redirect_stdout(output):
            status = probe.main(["synthetic", "--pairs", "3", "--reps", "16", "--sms", "188", "--ptxas-pair"])
        self.assertEqual(status, 0)
        report = json.loads(output.getvalue())
        self.assertEqual(set(report["kernels"]), {"ptxas_o3", "ptxas_o1"})
        self.assertEqual(len(report["shapes"]), 5)
        for row in report["shapes"]:
            self.assertNotIn("transcript_time_overhead_pct", row)
            # Paired speedups are +25%, +150%, -37.5%. Ratio of medians would differ.
            speedup = row["ptxas_o1_speedup_vs_o3_pct"]
            for key, value in dict(median=25, mad=62.5, min=-37.5, max=150).items():
                self.assertAlmostEqual(speedup[key], value)
        times = report["shapes"][0]["mirrored_us_per_panel"]
        self.assertEqual(times, {"ptxas_o3": [125, 375, 625], "ptxas_o1": [100, 150, 1000]})

    def test_ptxas_rejects_mixed_formats(self):
        legacy, paired = synthetic(), synthetic_ptxas()
        with self.assertRaises(ValueError):
            analyze(paired)
        for index in (6, 7, 8, 12, 13, 14, -2):
            for mode, source, other in ((False, legacy, paired), (True, paired, legacy)):
                rows = source.copy()
                rows[index] = other[index]
                with self.subTest(index=index, ptxas_pair=mode), self.assertRaises(ValueError):
                    probe.analyze(stream(rows), pairs=3, reps=16, sms=188, ptxas_pair=mode)
        for extra in (dict(second_transcript_words=61440), dict(final_xor_words=61440)):
            rows = synthetic_ptxas()
            rows[8].update(extra)
            with self.assertRaises(ValueError):
                probe.analyze(stream(rows), pairs=3, reps=16, sms=188, ptxas_pair=True)

    def test_pair_first_and_normalize_mac_count(self):
        result = analyze(synthetic())
        self.assertEqual(result["scope"], "resident_kernel_only")
        self.assertEqual(result["samples"], 60)
        self.assertEqual(result["kernels"][LAST]["capacity_ctas"], 376)
        rows = result["shapes"]
        self.assertEqual(len(rows), 5)
        baseline = rows[0]["variants"][LAST]
        self.assertAlmostEqual(baseline["us_per_panel"]["median"], 300)
        self.assertAlmostEqual(baseline["kernel_tmac_s"]["median"], 32212254720 / 300e6)
        for row in rows:
            self.assertAlmostEqual(row["transcript_time_overhead_pct"]["median"], 25)
            for metrics in row["variants"].values():
                ratio = metrics["rate_ratio_to_1536x5120"]
                if row["n"] == 6016:
                    self.assertAlmostEqual(ratio["median"], 2)
                    self.assertAlmostEqual(ratio["mad"], 1.5)
                    self.assertAlmostEqual(ratio["min"], 0.5)
                    self.assertAlmostEqual(ratio["max"], 4)
                else:
                    self.assertAlmostEqual(ratio["median"], 1)

    def test_reject_wrong_record_fields_types_or_counts(self):
        changes = {
            0: dict(fingerprint=1, ctas=481, n=4096, mac_per_panel=0),
            5: dict(pci_bus_id="bad", sm_count=60, cuda_driver_api=False, ordinal=-1),
            6: dict(binary_version=100, threads_per_cta=256, num_regs=0, local_bytes=-1,
                    capacity_ctas=563, max_cta_per_sm=3.0),
            7: dict(variant=FULL),
            8: dict(transcript_words=0, final_xor_words=0, sampled_cells=128),
            13: dict(position=1, pair=False, variant=FULL, k=65536, m=3072, ctas=564, reps=15,
                     last_wave_ctas=480, waves=1, event_ms=0, nominal_tmac_s=1, us_per_panel=1),
            14: dict(start_unix_ns=1, end_unix_ns=1, event_ms=float("nan"),
                     nominal_tmac_s=float("inf"), us_per_panel=True),
            -1: dict(samples=59, gpu_observed=1, type="failed"),
        }
        for index, fields in changes.items():
            for field, value in fields.items():
                with self.subTest(index=index, field=field), self.assertRaises(ValueError):
                    rows = synthetic()
                    rows[index][field] = value
                    analyze(rows)

    def test_reject_missing_duplicate_or_reordered_rows(self):
        rows = synthetic()
        for broken in (rows[:-1], rows + rows[-1:], rows[:5] + [dict(type="complete", samples=0, gpu_observed=False)],
                       rows[:11] + rows[12:], rows[:17] + rows[18:], rows[:17] + rows[16:],
                       rows[:13] + rows[33:53] + rows[13:33] + rows[53:]):
            with self.assertRaises(ValueError):
                analyze(broken)
        for options in (dict(pairs=2), dict(pairs=4), dict(reps=8), dict(sms=60)):
            with self.assertRaises(ValueError):
                analyze(rows, **options)

    def test_rotation_and_mirrored_order_are_part_of_plan(self):
        for i, j in ((13, 14), (31, 32), (33, 35)):
            rows = synthetic()
            for key in ("position", "start_unix_ns", "end_unix_ns"):
                rows[i][key], rows[j][key] = rows[j][key], rows[i][key]
            rows[i], rows[j] = rows[j], rows[i]
            with self.assertRaises(ValueError):
                analyze(rows)

    def test_cli_synthetic_and_sanitized_errors(self):
        data = stream(synthetic(10)).getvalue()
        for payload, code in ((data, 0), (data[:-1], 1), (data + b"\n", 1),
                              (data.replace(b'"samples":', b'"samples":200,"samples":'), 1),
                              (data.replace(b'"ordinal":', b'"unknown":1,"ordinal":'), 1)):
            output = io.StringIO()
            with patch.object(Path, "open", return_value=io.BytesIO(payload)), redirect_stdout(output):
                status = probe.main(["private-input", "--pairs", "10", "--reps", "16", "--sms", "188"])
            self.assertEqual(status, code)
            text = output.getvalue()
            for hidden in ("private", "pci_bus_id", "be:00", "ordinal", "unix_ns", "fingerprint"):
                self.assertNotIn(hidden, text)
            report = json.loads(text)
            if code:
                self.assertEqual(set(report), {"error"})
            else:
                self.assertEqual(report["samples"], 200)


if __name__ == "__main__":
    unittest.main()
