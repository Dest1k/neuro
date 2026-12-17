"""Synthetic offline tests for fleet_energy. No worker, GPU, clock or network."""
import copy
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import fleet_energy


class EnergySummaryTests(unittest.TestCase):
    def setUp(self):
        self.cards = {i: f"GPU-00000000-0000-0000-0000-{i:012d}" for i in range(4)}

    def sample(self, device, time_ns, *, uuid=None, power_mw=1000, temp_c=50,
               used_bytes=100, total_bytes=4096):
        if uuid is None:
            uuid = self.cards.get(device, self.cards[0])
        return dict(device=device, uuid=uuid, time_ns=time_ns, power_mw=power_mw,
                    temp_c=temp_c, used_bytes=used_bytes, total_bytes=total_bytes)

    def summarize(self, samples, devices, first_ns, last_ns, max_gap_ns):
        return fleet_energy.summarize_energy(
            samples, devices, first_ns, last_ns, max_gap_ns=max_gap_ns)

    def test_single_card_slope_clips_edges_and_uses_real_peaks(self):
        devices = {0: self.cards[0]}
        samples = [
            self.sample(0, 0, power_mw=0, temp_c=90, used_bytes=900),
            self.sample(0, 50_000_000, power_mw=1000, temp_c=60, used_bytes=500),
            self.sample(0, 100_000_000, power_mw=2000, temp_c=80, used_bytes=800),
        ]
        before = copy.deepcopy(samples)
        result = self.summarize(samples, devices, 20_000_000, 80_000_000, 50_000_000)
        card = result["per_device"]["0"]
        self.assertEqual(samples, before)
        self.assertEqual(card["uuid"], self.cards[0])
        self.assertEqual(card["total_bytes"], 4096)
        self.assertAlmostEqual(card["energy_j"], 0.06, places=12)
        self.assertAlmostEqual(card["mean_power_w"], 1.0, places=12)
        self.assertEqual((card["peak_temp_c"], card["peak_used_bytes"]), (60, 500))
        self.assertAlmostEqual(result["total_energy_j"], 0.06, places=12)
        self.assertAlmostEqual(result["mean_power_w"], 1.0, places=12)
        self.assertEqual((result["first_ns"], result["last_ns"], result["window_ns"]),
                         (20_000_000, 80_000_000, 60_000_000))
        self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)

    def test_single_card_exact_boundaries_and_constant_power(self):
        devices = {0: self.cards[0]}
        samples = [self.sample(0, 0, power_mw=750, temp_c=50, used_bytes=100),
                   self.sample(0, 100_000_000, power_mw=750, temp_c=60, used_bytes=200)]
        result = self.summarize(samples, devices, 0, 100_000_000, 100_000_000)
        card = result["per_device"]["0"]
        self.assertAlmostEqual(card["energy_j"], 0.075, places=12)
        self.assertAlmostEqual(card["mean_power_w"], 0.75, places=12)
        self.assertEqual((card["peak_temp_c"], card["peak_used_bytes"]), (60, 200))
        self.assertAlmostEqual(result["total_energy_j"], 0.075, places=12)
        self.assertAlmostEqual(result["mean_power_w"], 0.75, places=12)

    def test_four_cards_sum_energy_and_mean_power(self):
        devices = {i: self.cards[i] for i in range(4)}
        samples = []
        for stamp, base_mw in ((0, 500), (50_000_000, 1000), (100_000_000, 1500)):
            for device in devices:
                inside = stamp == 50_000_000
                samples.append(self.sample(
                    device, stamp, power_mw=(device + 1) * base_mw,
                    temp_c=40 + device if inside else (90 if stamp == 0 else 80),
                    used_bytes=100 * (device + 1) if inside else (900 if stamp == 0 else 800)))
        result = self.summarize(samples, devices, 20_000_000, 80_000_000, 50_000_000)
        self.assertEqual(sorted(result["per_device"]), ["0", "1", "2", "3"])
        for device in devices:
            card = result["per_device"][str(device)]
            self.assertEqual(card["uuid"], self.cards[device])
            self.assertAlmostEqual(card["energy_j"], 0.06 * (device + 1), places=12)
            self.assertAlmostEqual(card["mean_power_w"], device + 1, places=12)
            self.assertEqual((card["peak_temp_c"], card["peak_used_bytes"]),
                             (40 + device, 100 * (device + 1)))
        self.assertAlmostEqual(result["total_energy_j"], 0.6, places=12)
        self.assertAlmostEqual(result["mean_power_w"], 10.0, places=12)
        self.assertAlmostEqual(
            result["total_energy_j"], sum(v["energy_j"] for v in result["per_device"].values()),
            places=12)
        self.assertAlmostEqual(
            result["mean_power_w"],
            sum(v["mean_power_w"] for v in result["per_device"].values()), places=12)

    def test_gap_losses_boundaries_and_exact_gap_limit(self):
        devices = {0: self.cards[0]}
        stamps = (0, 100_000_000, 200_000_000, 300_000_000)
        base = [self.sample(0, stamp) for stamp in stamps]
        result = self.summarize(base, devices, 0, 300_000_000, 100_000_000)
        self.assertAlmostEqual(result["total_energy_j"], 0.3, places=12)
        self.assertAlmostEqual(result["mean_power_w"], 1.0, places=12)

        with self.subTest(case="lost middle sample"):
            with self.assertRaises(ValueError):
                self.summarize([base[0], base[2], base[3]], devices,
                               0, 300_000_000, 100_000_000)
        with self.subTest(case="gap exactly at the limit"):
            self.summarize([base[0], base[2], base[3]], devices,
                           0, 300_000_000, 200_000_000)
        with self.subTest(case="gap just over the limit"):
            with self.assertRaises(ValueError):
                self.summarize(base, devices, 0, 300_000_000, 99_999_999)
        with self.subTest(case="inner window still has valid gaps"):
            result = self.summarize(base, devices, 50_000_000, 250_000_000, 100_000_000)
            self.assertAlmostEqual(result["total_energy_j"], 0.2, places=12)
        with self.subTest(case="gap wholly outside the window is ignored"):
            outside = [self.sample(0, 0), self.sample(0, 50_000_000),
                       self.sample(0, 100_000_000), self.sample(0, 1_000_000_000)]
            result = self.summarize(outside, devices, 0, 100_000_000, 100_000_000)
            self.assertAlmostEqual(result["total_energy_j"], 0.1, places=12)
        with self.subTest(case="missing left edge"):
            with self.assertRaises(ValueError):
                self.summarize(base[1:], devices, 50_000_000, 300_000_000, 100_000_000)
        with self.subTest(case="missing right edge"):
            with self.assertRaises(ValueError):
                self.summarize(base, devices, 0, 350_000_000, 100_000_000)
        with self.subTest(case="gap straddling the right edge"):
            straddle = [self.sample(0, 0), self.sample(0, 100_000_000),
                        self.sample(0, 400_000_000)]
            with self.assertRaises(ValueError):
                self.summarize(straddle, devices, 50_000_000, 150_000_000, 150_000_000)

    def test_no_real_sample_inside_window_is_a_gap(self):
        devices = {0: self.cards[0]}
        samples = [self.sample(0, 0), self.sample(0, 200_000_000)]
        with self.assertRaises(ValueError):
            self.summarize(samples, devices, 50_000_000, 150_000_000, 250_000_000)

    def test_permutations_and_hidden_duplicates(self):
        devices = {0: self.cards[0]}
        samples = [self.sample(0, 0), self.sample(0, 100_000_000),
                   self.sample(0, 200_000_000)]
        with self.subTest(case="within-device permutation"):
            with self.assertRaises(ValueError):
                self.summarize([samples[0], samples[2], samples[1]], devices,
                               0, 200_000_000, 100_000_000)
        with self.subTest(case="exact duplicate row"):
            with self.assertRaises(ValueError):
                self.summarize([samples[0], samples[1], samples[1]], devices,
                               0, 200_000_000, 100_000_000)
        with self.subTest(case="same time different value"):
            duplicate = copy.deepcopy(samples[1])
            duplicate["power_mw"] = 2000
            with self.assertRaises(ValueError):
                self.summarize([samples[0], duplicate, samples[1]], devices,
                               0, 200_000_000, 100_000_000)
        with self.subTest(case="duplicate uuid in map"):
            with self.assertRaises(ValueError):
                self.summarize(samples, {0: self.cards[0], 1: self.cards[0]},
                               0, 200_000_000, 100_000_000)
        with self.subTest(case="uuid substitution"):
            swapped = copy.deepcopy(samples)
            swapped[0]["uuid"] = self.cards[1]
            with self.assertRaises(ValueError):
                self.summarize(swapped, devices, 0, 200_000_000, 100_000_000)
        with self.subTest(case="uuid swapped with another mapped card"):
            two = {0: self.cards[0], 1: self.cards[1]}
            rows = [self.sample(d, t) for d in two for t in (0, 200_000_000)]
            rows[0]["uuid"] = self.cards[1]
            with self.assertRaises(ValueError):
                self.summarize(rows, two, 0, 200_000_000, 200_000_000)
        with self.subTest(case="foreign device"):
            foreign = copy.deepcopy(samples)
            foreign[0]["device"] = 1
            with self.assertRaises(ValueError):
                self.summarize(foreign, devices, 0, 200_000_000, 100_000_000)
        with self.subTest(case="missing device"):
            with self.assertRaises(ValueError):
                self.summarize(samples, {0: self.cards[0], 1: self.cards[1]},
                               0, 200_000_000, 100_000_000)

    def test_bool_and_integer_ranges(self):
        devices = {0: self.cards[0]}

        def valid():
            return [self.sample(0, 0, used_bytes=1, total_bytes=4096),
                    self.sample(0, 100_000_000, used_bytes=1, total_bytes=4096)]

        def fails(samples=None, *, cards=None, first=0, last=100_000_000,
                  gap=100_000_000):
            with self.assertRaises(ValueError):
                self.summarize(valid() if samples is None else samples,
                               devices if cards is None else cards, first, last, gap)

        for field in ("device", "time_ns", "power_mw", "temp_c", "used_bytes",
                      "total_bytes"):
            with self.subTest(field=field):
                broken = valid()
                broken[0][field] = True
                fails(broken)
        with self.subTest(field="uuid"):
            broken = valid()
            broken[0]["uuid"] = True
            fails(broken)
        for field, value in (("time_ns", -1), ("time_ns", 2**63),
                             ("power_mw", -1), ("power_mw", 2**63),
                             ("temp_c", -274), ("temp_c", 201),
                             ("used_bytes", -1), ("used_bytes", 2**63),
                             ("total_bytes", 0), ("total_bytes", 2**63)):
            with self.subTest(field=field, value=value):
                broken = valid()
                broken[0][field] = value
                fails(broken)
        with self.subTest(case="used over total"):
            broken = valid()
            broken[0]["used_bytes"] = broken[0]["total_bytes"] + 1
            fails(broken)
        with self.subTest(case="total changes"):
            broken = valid()
            broken[1]["total_bytes"] += 1
            fails(broken)
        for kwargs in (dict(first=True), dict(first=-1), dict(first=100_000_000),
                       dict(first=2**63), dict(last=True), dict(last=0),
                       dict(last=2**63), dict(gap=True), dict(gap=0), dict(gap=-1),
                       dict(gap=2**63)):
            with self.subTest(case=kwargs):
                fails(**kwargs)
        with self.subTest(case="samples not a list"):
            fails(tuple(valid()))
        with self.subTest(case="sample not a dict"):
            fails([valid()[0], 3])
        with self.subTest(case="missing field"):
            broken = valid()
            del broken[0]["temp_c"]
            fails(broken)
        for cards in ({}, {True: self.cards[0]}, {-1: self.cards[0]},
                      {0: ""}, {0: 3}, {0: self.cards[0], 1: self.cards[0]}):
            with self.subTest(cards=cards):
                fails(cards=cards)

    def test_aliases_and_invalid_ids_fail_even_with_matching_samples(self):
        first = "GPU-abcdef01-2345-6789-abcd-0123456789ab"
        for alias in (first.upper(), first + " ", " ", "GPU-abcdef", "GPU-" + "0" * 36):
            with self.subTest(alias=alias):
                cards = {0: first, 3: alias}
                samples = [self.sample(d, t, uuid=u) for d, u in cards.items() for t in (0, 100)]
                with self.assertRaises(ValueError):
                    self.summarize(samples, cards, 0, 100, 100)

    def test_unequal_slopes_and_non_aligned_boundaries(self):
        origin = 2**63 - 120_000_003
        ms = 1_000_000
        samples = [self.sample(0, origin + t * ms, power_mw=p, temp_c=c)
                   for t, p, c in ((0, 1000, 85), (30, 4000, 50), (110, 0, 87))]
        args = samples, {0: self.cards[0]}, origin + 10 * ms, origin + 85 * ms
        result = self.summarize(*args, 80 * ms)
        # 2 to 4 W over 20 ms, then 4 to 1.25 W over 55 ms.
        self.assertAlmostEqual(result["total_energy_j"], 0.060 + 0.144375, places=14)
        self.assertAlmostEqual(result["mean_power_w"], 2.725, places=14)
        self.assertEqual(result["per_device"]["0"]["peak_temp_c"], 50)
        with self.assertRaises(ValueError):
            self.summarize(*args, 80 * ms - 1)

    def test_inclusive_integer_edges(self):
        devices = {0: self.cards[0]}
        samples = [
            self.sample(0, 0, power_mw=0, temp_c=-273, used_bytes=1, total_bytes=1),
            self.sample(0, 100_000_000, power_mw=0, temp_c=200, used_bytes=1, total_bytes=1),
        ]
        result = self.summarize(samples, devices, 0, 100_000_000, 100_000_000)
        card = result["per_device"]["0"]
        self.assertEqual((card["energy_j"], card["mean_power_w"]), (0.0, 0.0))
        self.assertEqual((card["peak_temp_c"], card["peak_used_bytes"]), (200, 1))
        self.assertEqual(card["total_bytes"], 1)


if __name__ == "__main__":
    unittest.main()
