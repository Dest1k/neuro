"""Offline fabricated verifier reports. These fixtures are not GPU results."""
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import paired_panel_stats as stats


def report(rows, *, legacy=False, first="SNNS"):
    runs = []
    serial = 0
    for q, values in enumerate(rows):
        order = first if q % 2 == 0 else {"SNNS": "NSSN", "NSSN": "SNNS"}[first]
        for mode, count in zip(order.lower(), values):
            keys = [f"{i:064x}" for i in range(serial, serial + count)]
            serial += count
            runs.append(dict(passed=True, cert_version=3, nbits=stats.panel.NBITS, seconds=100,
                             reference_sha256=stats.panel.CHECKER_SHA256, upstream_commit=stats.panel.REFERENCE,
                             mode=mode, shape=list(stats.panel.SHAPES[mode]), job_sha256=f"{q:064x}",
                             receipts=count, verified=count, unique_verified_solutions=count,
                             unique_raw_proofs=count, unique_solutions=count, unique_a_roots=count,
                             solution_keys=keys, timing="legacy_rounded_s" if legacy else "recv_ns_[0,T)",
                             receipt_ns=None if legacy else list(range(count))))
    return dict(passed=True, cert_version=3, nbits=stats.panel.NBITS, exact_timing=not legacy,
                unique_verified_solutions=serial, duplicates_between_captures=0, captures=runs)


def mirrors(n_counts):
    # S=100 per independent unit. Vary only the fourth N count.
    rows = []
    for n in n_counts:
        rows.extend(([25, 25, 25, 25], [25, 25, 25, n - 75]))
    data = report(rows)
    for i, run in enumerate(data["captures"]):
        n = run["mode"] == "n"
        run["trial"] = dict(schema="pearl-panel-trial-v1", engine=run["mode"], seconds=100,
                            run_mode="standalone" if n else "srb", batch=n, compact=False, progress=n,
                            attempt_timing=False, srb_id=None if n else 1, device_index=2,
                            driver_version="555.01", pci_bus_id="00000000:ab:00.0", gpu_sha256="a"*64,
                            capture_sha256="b"*64, executable_sha256=("c" if n else "d")*64,
                            start_ns=101 * i * stats.SECOND, acknowledged_frames=run["receipts"],
                            trial_sha256=f"{3*i:064x}", manifest_sha256=f"{3*i+1:064x}",
                            timing_sha256=f"{3*i+2:064x}", stdout_sha256="f"*64 if n else None)
    return data


class PairedTests(unittest.TestCase):
    def test_one_legacy_quartet_has_only_sample_ratio(self):
        data = report([[131, 121, 124, 127]], legacy=True)
        result = stats.analyze(data)
        self.assertAlmostEqual(result["R"], 245 / 258)
        self.assertEqual(result["ci95"], [0.0, None])
        self.assertEqual(result["mirror_pairs"], 0)
        self.assertIn("rounded_legacy_receipts", result["review_blockers"])
        self.assertEqual(result["status"], "descriptive_only")
        with self.assertRaisesRegex(ValueError, "rounded"):
            stats.analyze(data, start_ns=1)

    def test_reverse_order_and_pooled_rates_not_average_of_ratios(self):
        data = report([[3, 5, 5, 3], [10, 4, 4, 10]], first="NSSN")
        result = stats.analyze(data, planned_pairs=1)
        self.assertEqual([b["order"] for b in result["blocks"]], ["NSSN", "SNNS"])
        self.assertEqual(result["mirror_pairs"], 1)
        self.assertEqual(result["seconds_per_miner"], 400)
        self.assertAlmostEqual(result["R"], 14 / 30)
        self.assertAlmostEqual(result["n_per_s"], 14 / 400)
        self.assertAlmostEqual(result["s_per_s"], 30 / 400)
        self.assertEqual(result["ci95"], [0.0, None])

    def test_paired_fieller_reduces_to_t_when_s_is_constant(self):
        data = mirrors([100, 102])
        result = stats.analyze(data, planned_pairs=2)
        self.assertEqual(result["mirror_pairs"], 2)
        self.assertAlmostEqual(result["R"], 1.01)
        self.assertTrue(result["sample_ge_one"])
        # df=1, t is Cauchy, SE of the mean count is 1.
        for bound, sign in zip(result["ci95"], [-1, 1]):
            self.assertAlmostEqual(bound, (101 + sign * 12.706204736) / 100)
        self.assertEqual(result["review_blockers"], ["too_few_mirror_pairs"])
        self.assertIsNone(result["lower_ge_one"])
        self.assertFalse(result["parity_confirmed"])

    def test_covariance_and_unbounded_cases(self):
        bounds, reason = stats._fieller([(10, 11), (20, 21), (30, 31), (40, 41)])
        # N=S+1, so invert the usual t bounds on mean(S).
        self.assertIsNone(reason)
        self.assertAlmostEqual(bounds[0], 1 + 1 / (25 + 3.182446305 * (500/12)**.5))
        self.assertAlmostEqual(bounds[1], 1 + 1 / (25 - 3.182446305 * (500/12)**.5))
        for pairs in ([(1, 1), (2, 2)], [(0, 0), (0, 9)], [(1, 8), (1000, 2)]):
            interval, reason = stats._fieller(pairs)
            self.assertTrue(reason)
            self.assertEqual(interval, [0.0, None])

    def test_interval_above_one_never_certifies_external_conditions(self):
        data = mirrors(range(120, 128))
        self.assertEqual(stats.analyze(data)["review_blockers"], ["sample_size_not_supplied"])
        result = stats.analyze(data, planned_pairs=8)
        self.assertGreater(result["ci95"][0], 1)
        self.assertTrue(result["lower_gt_one"] and result["lower_ge_one"])
        self.assertEqual(result["status"], "requires_external_review")
        self.assertFalse(result["parity_confirmed"])
        self.assertTrue(result["external_checks"])
        with self.assertRaisesRegex(ValueError, "fixed plan"):
            stats.analyze(data, planned_pairs=9)

    def test_half_open_window_and_no_positive_denominator(self):
        data = report([[5, 4, 3, 1]])
        result = stats.analyze(data, start_ns=1, stop_ns=4)
        self.assertEqual(result["blocks"][0]["counts"], [3, 3, 2, 0])
        self.assertAlmostEqual(result["R"], 5 / 3)
        self.assertEqual(result["seconds_per_miner"], 6e-9)
        empty = stats.analyze(data, start_ns=8)
        self.assertIsNone(empty["R"])
        self.assertIsNone(empty["sample_ge_one"])
        for bounds in ((-1, 2), (3, 3), (0, 101 * stats.SECOND), (0, 3.0)):
            with self.assertRaises(ValueError):
                stats.analyze(data, start_ns=bounds[0], stop_ns=bounds[1])

    def test_detect_tampering_even_outside_selected_window(self):
        for alter in (
            lambda d: d.update(passed=False),
            lambda d: d.update(duplicates_between_captures=1),
            lambda d: d.update(unique_verified_solutions=123),
            lambda d: d.update(nbits="0x1b020000"),
            lambda d: d["captures"].pop(),
            lambda d: d["captures"][6]["solution_keys"].__setitem__(0, "0" * 64),
        ):
            data = mirrors([100, 102])
            alter(data)
            with self.assertRaises(ValueError):
                stats.analyze(data, start_ns=1)

    def test_noncomparable_data(self):
        for field, value in (("job_sha256", "f" * 64), ("reference_sha256", "f" * 64),
                             ("shape", stats.panel.SHAPES["compact"]), ("seconds", 101),
                             ("unique_a_roots", 1),
                             ("cert_version", 2), ("nbits", "0x1b020000"), ("verified", 1),
                             ("receipt_ns", []), ("receipt_ns", [100 * stats.SECOND] * 25),
                             ("receipt_ns", list(range(25))[::-1]), ("solution_keys", [None]*25),
                             ("timing", "legacy_rounded_s"), ("mode", "s")):
            data = mirrors([100, 102])
            data["captures"][2][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                stats.analyze(data)

    def test_does_not_sort_launches_or_rebalance_order(self):
        for rows in ([[1, 1, 1, 1]] * 3, [[1, 1, 1]]):
            with self.assertRaises(ValueError):
                stats.analyze(report(rows))
        data = report([[1, 1, 1, 1]] * 2)
        data["captures"][4:8] = data["captures"][6:8] + data["captures"][4:6]
        with self.assertRaisesRegex(ValueError, "alternating"):
            stats.analyze(data)
        data = mirrors([100, 102])
        data["captures"][4:8] = sorted(data["captures"][4:8], key=lambda c: c["mode"])
        with self.assertRaisesRegex(ValueError, "alternating"):
            stats.analyze(data)

    def test_rejects_mixed_conditions_for_either_engine(self):
        for index, field, value in ((1, "gpu_sha256", "d"*64), (0, "device_index", 3),
                                    (3, "pci_bus_id", "00000000:ab:01.0"), (1, "driver_version", "555.02"),
                                    (0, "capture_sha256", "e"*64), (3, "executable_sha256", "f"*64),
                                    (2, "executable_sha256", "a"*64), (2, "batch", False),
                                    (3, "srb_id", 2), (1, "start_ns", 1), (2, "trial_sha256", "0"*64),
                                    (2, "timing_sha256", "bad"), (1, "acknowledged_frames", 0)):
            data = mirrors([100, 102])
            data["captures"][index]["trial"][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                stats.analyze(data)
        data = mirrors([100, 102])
        del data["captures"][1]["trial"]
        with self.assertRaisesRegex(ValueError, "mix"):
            stats.analyze(data)

    def test_untracked_exact_receipts_and_unlogged_workers_are_only_descriptive(self):
        data = mirrors(range(120, 128))
        for run in data["captures"]:
            if run["mode"] == "n":
                run["trial"].update(progress=False, stdout_sha256=None)
        result = stats.analyze(data, planned_pairs=8)
        self.assertIn("missing_neuro_progress", result["review_blockers"])
        for run in data["captures"]:
            run.pop("trial")
        result = stats.analyze(data, planned_pairs=8)
        self.assertEqual(result["status"], "descriptive_only")
        self.assertIn("missing_trial_evidence", result["review_blockers"])
        self.assertIsNone(result["lower_gt_one"])

    def test_controlled_and_diagnostic_modes_stay_separate(self):
        data = mirrors(range(120, 128))
        for run in data["captures"]:
            if run["mode"] == "n":
                run["shape"] = stats.panel.SHAPES["compact"]
                run["trial"].update(compact=True, run_mode="controlled", batch=False, attempt_timing=True)
        result = stats.analyze(data, planned_pairs=8)
        self.assertEqual(result["conditions"]["run_mode"], "controlled")
        self.assertEqual(result["review_blockers"], ["diagnostic_attempt_timing"])
        data["captures"][1]["trial"].update(attempt_timing=False)
        with self.assertRaisesRegex(ValueError, "mixed worker"):
            stats.analyze(data)
        data["captures"][1]["trial"].update(batch=True, run_mode="standalone")
        with self.assertRaisesRegex(ValueError, "mixed worker"):
            stats.analyze(data)

    def test_pipe_and_state_captures_cannot_be_pooled(self):
        data = mirrors([100, 102])
        trials = []
        for run in data["captures"]:
            if run["mode"] == "n":
                run["shape"] = stats.panel.SHAPES["compact"]
                run["trial"].update(compact=True, run_mode="controlled", batch=False, pipe=True,
                                    pipe_sequence=80 + len(trials), pipe_closed_at_exit=bool(len(trials) % 2))
                trials.append(run["trial"])
        self.assertTrue(stats.analyze(data)["conditions"]["pipe"])
        for i, trial in enumerate(trials):
            for key in ("pipe", "pipe_sequence", "pipe_closed_at_exit"):
                del trial[key]
            if i == 0:
                with self.assertRaisesRegex(ValueError, "mixed worker"):
                    stats.analyze(data)
        self.assertFalse(stats.analyze(data)["conditions"]["pipe"])

    def test_multiple_srb_solutions_per_a_are_allowed(self):
        data = mirrors([100, 102])
        data["captures"][0]["unique_a_roots"] = 1
        self.assertEqual(stats.analyze(data)["s"], 200)

    def test_cli_stdin(self):
        data = mirrors([100, 102])
        with patch.object(sys, "stdin", io.StringIO(json.dumps(data))), \
                patch.object(sys, "argv", ["stats", "--planned-pairs", "2"]), \
                patch.object(sys, "stdout", io.StringIO()) as output:
            stats.main()
        self.assertEqual(json.loads(output.getvalue())["R"], 1.01)


if __name__ == "__main__":
    unittest.main()
