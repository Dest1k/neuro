"""Synthetic offline tests for fleet_phase_energy. No worker, GPU or network."""
import copy
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import fleet_phase_energy


class PhaseEnergyTests(unittest.TestCase):
    def setUp(self):
        self.cards = {i: f"GPU-00000000-0000-0000-0000-{i:012d}" for i in range(4)}
        self.report_devices = [3, 1, 0, 2]
        self.devices = {d: self.cards[d] for d in self.report_devices}
        self.spec = [
            (0, 0, 100, [100], [1]),
            (1, 200, 400, [400], [1]),
            (2, 600, 1000, [1000], [2]),
            (3, 1200, 1800, [1700, 1800], [2, 3]),
            (4, 2000, 2300, [2300], [1]),
            (5, 2500, 3000, [3000], [2]),
            (6, 3200, 3900, [3800, 3900], [2, 3]),
            (7, 4100, 4200, [4200], [1]),
        ]
        self.report = self._report()
        self.samples = self._samples()
        self.gap = 100_000_000

    def _report(self):
        calls = []
        for index, entry_ms, _end_ms, done_ms, tokens in self.spec:
            rows = [dict(ok=True, error=None, request_in_ns=entry_ms * 1_000_000,
                         done_ns=done * 1_000_000, completion_tokens=count,
                         start_ns=entry_ms * 1_000_000 + 1,
                         first_ns=entry_ms * 1_000_000 + 2,
                         last_ns=done * 1_000_000)
                    for done, count in zip(done_ms, tokens)]
            calls.append(dict(index=index, controlled=4 <= index <= 6, batch=rows))
        return dict(devices=list(self.report_devices), calls=calls)

    def _samples(self):
        power = {0: 1000, 1: 1000, 2: 2000, 3: 3000,
                 4: 500, 5: 1500, 6: 2500, 7: 500}
        temp = {0: 40, 1: 50, 2: 55, 3: 60, 4: 65, 5: 70, 6: 75, 7: 40}
        used = {0: 50, 1: 100, 2: 200, 3: 300, 4: 400, 5: 500, 6: 600, 7: 50}
        rows = []
        for stamp_ms in range(0, 4201, 100):
            group = next((index for index, first, last, _, _ in self.spec
                          if first <= stamp_ms <= last), None)
            if group is None:
                base_power, base_temp, base_used = 9000, 99, 1000
            else:
                base_power, base_temp, base_used = power[group], temp[group], used[group]
            for device in self.report_devices:
                rows.append(dict(
                    device=device, uuid=self.devices[device],
                    time_ns=stamp_ms * 1_000_000,
                    power_mw=base_power * (device + 1),
                    temp_c=base_temp + device,
                    used_bytes=base_used + 100 * device,
                    total_bytes=4096))
        return rows

    def summarize(self, report=None, samples=None, devices=None, gap=None):
        return fleet_phase_energy.summarize_phase_energy(
            self.report if report is None else report,
            self.samples if samples is None else samples,
            self.devices if devices is None else devices,
            max_gap_ns=self.gap if gap is None else gap)

    def test_phases_exclude_pauses_and_count_parallel_pair_once(self):
        result = self.summarize()
        baseline, controlled = result["baseline"], result["controlled"]
        self.assertEqual((baseline["duration_ns"], controlled["duration_ns"]),
                         (1_200_000_000, 1_500_000_000))
        self.assertAlmostEqual(baseline["energy_j"], 28.0, places=12)
        self.assertAlmostEqual(controlled["energy_j"], 26.5, places=12)
        self.assertAlmostEqual(baseline["mean_power_w"], 28.0 / 1.2, places=12)
        self.assertAlmostEqual(controlled["mean_power_w"], 26.5 / 1.5, places=12)
        self.assertEqual((baseline["tokens"], controlled["tokens"]), (8, 8))
        self.assertAlmostEqual(baseline["j_per_token"], 3.5, places=12)
        self.assertAlmostEqual(controlled["j_per_token"], 26.5 / 8, places=12)
        self.assertEqual([g["index"] for g in baseline["groups"]], [1, 2, 3])
        self.assertEqual([g["index"] for g in controlled["groups"]], [4, 5, 6])
        self.assertEqual([g["controlled"] for g in baseline["groups"]], [False] * 3)
        self.assertEqual([g["controlled"] for g in controlled["groups"]], [True] * 3)
        self.assertEqual([g["duration_ns"] for g in baseline["groups"]],
                         [200_000_000, 400_000_000, 600_000_000])
        self.assertEqual([g["duration_ns"] for g in controlled["groups"]],
                         [300_000_000, 500_000_000, 700_000_000])
        self.assertEqual([g["tokens"] for g in baseline["groups"]], [1, 2, 5])
        self.assertEqual([g["tokens"] for g in controlled["groups"]], [1, 2, 5])
        for group, energy, power, tokens in (
                (baseline["groups"][0], 2.0, 10.0, 1),
                (baseline["groups"][1], 8.0, 20.0, 2),
                (baseline["groups"][2], 18.0, 30.0, 5),
                (controlled["groups"][0], 1.5, 5.0, 1),
                (controlled["groups"][1], 7.5, 15.0, 2),
                (controlled["groups"][2], 17.5, 25.0, 5)):
            self.assertAlmostEqual(group["energy_j"], energy, places=12)
            self.assertAlmostEqual(group["mean_power_w"], power, places=12)
            self.assertEqual(group["tokens"], tokens)
            self.assertAlmostEqual(group["j_per_token"], energy / tokens, places=12)
        for group, peak_temp, peak_used in (
                (baseline["groups"][0], 50, 100),
                (baseline["groups"][1], 55, 200),
                (baseline["groups"][2], 60, 300),
                (controlled["groups"][0], 65, 400),
                (controlled["groups"][1], 70, 500),
                (controlled["groups"][2], 75, 600)):
            for device in self.report_devices:
                card = group["per_device"][str(device)]
                self.assertEqual((card["peak_temp_c"], card["peak_used_bytes"]),
                                 (peak_temp + device, peak_used + 100 * device))
        decoded = json.loads(json.dumps(result, allow_nan=False))
        self.assertAlmostEqual(decoded["baseline"]["energy_j"], baseline["energy_j"], places=12)

    def test_per_card_energy_peaks_and_means(self):
        result = self.summarize()
        for phase, factor, peak_temp, peak_used in (
                (result["baseline"], 2.8, 60, 300),
                (result["controlled"], 2.65, 75, 600)):
            for device in self.report_devices:
                card = phase["per_device"][str(device)]
                self.assertEqual(card["uuid"], self.devices[device])
                self.assertAlmostEqual(card["energy_j"], factor * (device + 1), places=12)
                self.assertAlmostEqual(card["mean_power_w"],
                                       card["energy_j"] * 1e9 / phase["duration_ns"], places=12)
                self.assertEqual(card["peak_temp_c"], peak_temp + device)
                self.assertEqual(card["peak_used_bytes"], peak_used + 100 * device)
                self.assertEqual(card["total_bytes"], 4096)
            self.assertAlmostEqual(phase["energy_j"],
                                   sum(v["energy_j"] for v in phase["per_device"].values()),
                                   places=12)
            self.assertAlmostEqual(phase["mean_power_w"],
                                   sum(v["mean_power_w"] for v in phase["per_device"].values()),
                                   places=12)

    def fails(self, report=None, samples=None, devices=None, gap=None):
        with self.assertRaises(ValueError):
            self.summarize(report=report, samples=samples, devices=devices, gap=gap)

    def test_device_binding_and_substitution(self):
        report = copy.deepcopy(self.report)
        report["devices"] = [0, 1, 2, 4]
        self.fails(report=report)
        report = copy.deepcopy(self.report)
        report["devices"] = [3, 1, 0]
        self.fails(report=report)
        report = copy.deepcopy(self.report)
        report["devices"] = [3, 1, 0, True]
        self.fails(report=report)
        report = copy.deepcopy(self.report)
        report["devices"] = tuple(self.report_devices)
        self.fails(report=report)
        self.fails(report=[])
        for devices in ({}, {3: self.cards[3], 1: self.cards[1], 0: self.cards[0]},
                        {3: self.cards[3], 1: self.cards[1], 0: self.cards[0], 9: self.cards[2]},
                        {True: self.cards[0], 1: self.cards[1], 0: self.cards[2], 2: self.cards[3]},
                        {3: self.cards[3], 1: self.cards[1], 0: self.cards[3], 2: self.cards[2]},
                        {3: self.cards[3], 1: self.cards[1], 0: "", 2: self.cards[2]},
                        {3: self.cards[3], 1: self.cards[1], 0: 3, 2: self.cards[2]},
                        []):
            self.fails(devices=devices)
        swapped = {3: self.cards[1], 1: self.cards[3], 0: self.cards[0], 2: self.cards[2]}
        self.fails(devices=swapped)
        reordered = {d: self.devices[d] for d in reversed(self.report_devices)}
        self.assertEqual(self.summarize(devices=reordered)["baseline"]["tokens"], 8)

    def test_call_sequence_control_flags_and_group_chronology(self):
        report = copy.deepcopy(self.report)
        report["calls"] = report["calls"][:7]
        self.fails(report=report)
        for index in (1, 2, 3, 5, 6):
            report = copy.deepcopy(self.report)
            report["calls"][index]["controlled"] = not report["calls"][index]["controlled"]
            self.fails(report=report)
        for index in (1, 2, 3, 4, 5, 6):
            report = copy.deepcopy(self.report)
            report["calls"][index]["index"] = True
            self.fails(report=report)
        for index in (0, 7):
            report = copy.deepcopy(self.report)
            report["calls"][index]["controlled"] = not report["calls"][index]["controlled"]
            report["calls"][index]["index"] = True
            self.assertEqual(self.summarize(report=report)["baseline"]["tokens"], 8)
        report = copy.deepcopy(self.report)
        report["calls"][3]["batch"].pop()
        self.fails(report=report)
        report = copy.deepcopy(self.report)
        report["calls"][3]["batch"][1]["request_in_ns"] += 1
        self.fails(report=report)
        report = copy.deepcopy(self.report)
        report["calls"][2]["batch"][0]["request_in_ns"] = 300_000_000
        self.fails(report=report)
        report = copy.deepcopy(self.report)
        report["calls"][1]["batch"][0]["done_ns"] = report["calls"][1]["batch"][0]["request_in_ns"]
        self.fails(report=report)
        report = copy.deepcopy(self.report)
        report["calls"][1]["batch"][0]["done_ns"] = True
        self.fails(report=report)
        report = copy.deepcopy(self.report)
        del report["calls"][1]["batch"][0]["request_in_ns"]
        self.fails(report=report)
        report = copy.deepcopy(self.report)
        report["calls"][1], report["calls"][2] = report["calls"][2], report["calls"][1]
        self.fails(report=report)
        report = copy.deepcopy(self.report)
        report["calls"][0] = None
        report["calls"][7] = {"junk": True}
        self.assertEqual(self.summarize(report=report)["controlled"]["tokens"], 8)

    def test_stream_errors_and_tokens(self):
        for field, value in (("ok", False), ("ok", 1), ("error", "bad"),
                             ("http_status", 503), ("http_status", 200.0),
                             ("completion_tokens", 2049), ("finish_reason", "error"),
                             ("completion_tokens", 0), ("completion_tokens", -1),
                             ("completion_tokens", True), ("completion_tokens", None),
                             ("completion_tokens", 1.5), ("completion_tokens", 2**63)):
            report = copy.deepcopy(self.report)
            report["calls"][1]["batch"][0][field] = value
            self.fails(report=report)
        report = copy.deepcopy(self.report)
        del report["calls"][1]["batch"][0]["completion_tokens"]
        self.fails(report=report)

    def test_group_bounds_must_include_the_observed_payload(self):
        for field, value in (("start_ns", 199_999_999), ("first_ns", 200_000_000),
                             ("last_ns", 200_000_001), ("done_ns", 300_000_000),
                             ("first_ns", False), ("last_ns", 400_000_000.0)):
            with self.subTest(field=field, value=value):
                report = copy.deepcopy(self.report)
                report["calls"][1]["batch"][0][field] = value
                self.fails(report=report)
        for field in ("start_ns", "first_ns", "last_ns"):
            report = copy.deepcopy(self.report)
            del report["calls"][4]["batch"][0][field]
            self.fails(report=report)

    def test_same_entry_cannot_hide_serial_requests(self):
        pair = self.report["calls"][3]["batch"]
        end = pair[0]["done_ns"]
        for start in (end, end + 50_000_000):
            pair[1].update(start_ns=start, first_ns=start + 1)
            self.fails()
        pair[1].update(start_ns=end - 1, first_ns=end + 1)
        pair.reverse()
        self.assertAlmostEqual(self.summarize()["baseline"]["energy_j"], 28.0)

    def test_trace_contradictions_and_incomplete_capture(self):
        row = self.report["calls"][3]["batch"][1]
        first, last = row["first_ns"], row["last_ns"]
        row.update(chunks=2, chunk_ns=[first, last])
        self.assertAlmostEqual(self.summarize()["baseline"]["energy_j"], 28.0)
        for bad in ([first, last + 1], [first - 1, last], [first, True, last],
                    [first, last + 1, last], [first, last - 1]):
            row.update(chunks=len(bad), chunk_ns=bad)
            self.fails()
        row.update(chunks=3, chunk_ns=[first, last])
        self.fails()
        row["chunks"] = 2
        self.report["finished"] = False
        self.fails()

    def test_gaps_wholly_inside_pauses_do_not_bias_either_phase(self):
        active = [(a * 1_000_000, b * 1_000_000) for _, a, b, _, _ in self.spec[1:7]]
        samples = [s for s in self.samples
                   if any(a <= s["time_ns"] <= b for a, b in active)]
        self.assertEqual(self.summarize(samples=samples), self.summarize())

    def test_correlated_attempts_must_be_distinct(self):
        rows = [r for call in self.report["calls"][1:7] for r in call["batch"]]
        for i, row in enumerate(rows, 1):
            row.update(request_id=f"{i:032x}", request_id_confirmed=True, http_status=200,
                       finish_reason="length")
        self.assertEqual(self.summarize()["controlled"]["tokens"], 8)
        rows[-1]["request_id"] = rows[0]["request_id"]
        self.fails()
        rows[-1].pop("request_id")
        rows[-1].pop("request_id_confirmed")
        self.fails()

    def test_incomplete_coverage_gaps_and_samples(self):
        samples = [row for row in copy.deepcopy(self.samples)
                   if not (row["device"] == 0 and 1_200_000_000 <= row["time_ns"] <= 1_800_000_000)]
        self.fails(samples=samples)
        samples = [row for row in copy.deepcopy(self.samples)
                   if row["time_ns"] != 800_000_000]
        self.fails(samples=samples)
        self.fails(gap=50_000_000)
        self.fails(samples=[])
        self.fails(samples=tuple(self.samples))
        samples = copy.deepcopy(self.samples)
        samples[0]["uuid"] = self.cards[0]
        self.fails(samples=samples)
        samples = copy.deepcopy(self.samples)
        samples[0]["device"] = 9
        self.fails(samples=samples)
        samples = copy.deepcopy(self.samples)
        samples[0]["total_bytes"] += 1
        self.fails(samples=samples)
        samples = copy.deepcopy(self.samples)
        samples[0]["used_bytes"] = samples[0]["total_bytes"] + 1
        self.fails(samples=samples)
        samples = copy.deepcopy(self.samples)
        samples[0]["power_mw"] = True
        self.fails(samples=samples)

    def test_max_gap_and_input_immutability(self):
        for gap in (True, 0, -1, 2**63):
            self.fails(gap=gap)
        samples = copy.deepcopy(self.samples)
        report = copy.deepcopy(self.report)
        devices = dict(self.devices)
        result = self.summarize()
        self.assertEqual(samples, self.samples)
        self.assertEqual(report, self.report)
        self.assertEqual(devices, self.devices)
        self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)


if __name__ == "__main__":
    unittest.main()
