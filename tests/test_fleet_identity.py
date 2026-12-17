"""Synthetic offline tests for fleet_identity. No worker, GPU or network."""
import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import fleet_identity
from fleet_energy import summarize_energy


class IdentityTests(unittest.TestCase):
    def setUp(self):
        self.devices = [3, 1, 0, 2]
        self.cards = {
            0: dict(device=0, uuid="GPU-00000000-0000-0000-0000-000000000000",
                    pci="0000:02:00.0", pid=4000, start_ticks=1000),
            1: dict(device=1, uuid="GPU-ABCDEF01-2345-6789-ABCD-EF0123456789",
                    pci="00000000:01:00.0", pid=4100, start_ticks=1100),
            2: dict(device=2, uuid="GPU-00000000-0000-0000-0000-000000000002",
                    pci="00000000:04:00.0", pid=4200, start_ticks=1200),
            3: dict(device=3, uuid="GPU-00000000-0000-0000-0000-000000000003",
                    pci="0000:03:1f.7", pid=4300, start_ticks=1300),
        }
        self.plan_order = [2, 0, 1, 3]
        self.times = list(range(1_000_000_000, 2_000_000_001, 100_000_000))
        self.first_ns = 1_100_000_000
        self.last_ns = 1_900_000_000
        self.max_gap_ns = 100_000_000

    def report(self):
        return dict(devices=list(self.devices),
                    workers={str(d): {"pid": self.cards[d]["pid"]} for d in self.devices})

    def plan(self):
        return [dict(self.cards[d]) for d in self.plan_order]

    def frames(self):
        frames = []
        for index, stamp in enumerate(self.times):
            order = [self.devices[(index + shift) % 4] for shift in range(4)]
            frames.append(dict(time_ns=stamp, cards=[dict(self.cards[d]) for d in order]))
        return frames

    def verify(self, report=None, plan=None, frames=None, first_ns=None,
               last_ns=None, gap=None):
        return fleet_identity.verify_identity(
            self.report() if report is None else report,
            self.plan() if plan is None else plan,
            self.frames() if frames is None else frames,
            self.first_ns if first_ns is None else first_ns,
            self.last_ns if last_ns is None else last_ns,
            max_gap_ns=self.max_gap_ns if gap is None else gap)

    def fails(self, report=None, plan=None, frames=None, first_ns=None,
              last_ns=None, gap=None):
        with self.assertRaises(ValueError):
            self.verify(report=report, plan=plan, frames=frames,
                        first_ns=first_ns, last_ns=last_ns, gap=gap)

    def test_valid_plan_and_permuted_cards_return_plan_mapping(self):
        result = self.verify()
        self.assertEqual(result, {d: self.cards[d]["uuid"] for d in self.devices})
        # Plan order and frame card order differ on every frame; identity is by device.
        frames = copy.deepcopy(self.frames())
        for index, frame in enumerate(frames):
            frame["cards"].reverse()
            frame["cards"] = frame["cards"][index % 4:] + frame["cards"][:index % 4]
        self.assertEqual(self.verify(frames=frames), result)

    def test_case_and_pci_domain_are_normalized(self):
        plan = copy.deepcopy(self.plan())
        frames = copy.deepcopy(self.frames())
        for entry in plan:
            if entry["device"] == 1:
                entry["uuid"] = entry["uuid"].upper()
                entry["pci"] = "0000:01:00.0"
        for frame in frames:
            for card in frame["cards"]:
                if card["device"] == 1:
                    card["uuid"] = "GPU-" + card["uuid"][4:].lower()
                    card["pci"] = "00000000:01:00.0".upper()
        result = self.verify(plan=plan, frames=frames)
        self.assertEqual(result[1], self.cards[1]["uuid"].upper())

    def test_swapping_two_devices_preserves_the_sets_but_breaks_the_plan(self):
        for field in ("uuid", "pci", "pid", "start_ticks"):
            frames = self.frames()
            one, two = frames[5]["cards"][:2]
            one[field], two[field] = two[field], one[field]
            self.fails(frames=frames)

    def test_hidden_duplicates_in_plan(self):
        def duplicate(field, value):
            plan = copy.deepcopy(self.plan())
            plan[0][field] = value
            return plan
        self.fails(plan=duplicate("device", self.plan_order[1]))
        self.fails(plan=duplicate("pid", self.cards[self.plan_order[1]]["pid"]))
        self.fails(plan=duplicate("uuid", self.cards[self.plan_order[1]]["uuid"].upper()))
        self.fails(plan=duplicate("pci", "00000000:02:00.0"))
        self.fails(plan=duplicate("pci", "0000:02:00.0".upper()))
        original = self.cards[1]["uuid"]
        self.fails(plan=duplicate("uuid", "GPU-" + original[4:].lower()))

    def test_energy_accepts_the_same_cards_but_rejects_rebinding(self):
        devices = self.verify()
        samples = [dict(device=d, uuid="GPU-" + uuid[4:].lower(), time_ns=t,
                        power_mw=1000, temp_c=40, used_bytes=1, total_bytes=2)
                   for t in self.times for d, uuid in devices.items()]

        def summarize():
            return summarize_energy(samples, devices, self.first_ns, self.last_ns,
                                    max_gap_ns=self.max_gap_ns)

        result = summarize()
        self.assertEqual(result["per_device"]["1"]["uuid"], self.cards[1]["uuid"])
        self.assertAlmostEqual(result["total_energy_j"], 3.2)
        row = next(s for s in samples if s["device"] == 1)
        original = row["uuid"]
        for bad in (devices[0], original.lower(), original[:-1], original[:-1] + "a"):
            row["uuid"] = bad
            with self.assertRaises(ValueError):
                summarize()

    def test_report_requires_exactly_four_connected_workers(self):
        for devices in ([0, 1, 2], [0, 1, 2, 3, 4], [0, 0, 1, 2],
                        [0, 1, 2, True], [0, 1, 2, -1],
                        [0, 1, 2, 2**31], tuple(self.devices)):
            report = self.report()
            report["devices"] = devices
            report["workers"] = {str(d): {"pid": 100 + i}
                                 for i, d in enumerate(devices) if type(d) is int}
            self.fails(report=report)
        report = self.report()
        del report["workers"]["3"]
        self.fails(report=report)
        report = self.report()
        report["workers"]["9"] = {"pid": 9999}
        self.fails(report=report)
        for worker in (None, {}, {"pid": True}, {"pid": 0}, {"pid": -1},
                       {"pid": 2**31}, {"pid": self.cards[1]["pid"]}):
            report = self.report()
            report["workers"]["3"] = worker
            self.fails(report=report)
        report = self.report()
        report["workers"]["3"]["pid"], report["workers"]["1"]["pid"] = (
            report["workers"]["1"]["pid"], report["workers"]["3"]["pid"])
        self.fails(report=report)
        with self.assertRaises(ValueError):
            fleet_identity.verify_identity([], self.plan(), self.frames(),
                                           self.first_ns, self.last_ns,
                                           max_gap_ns=self.max_gap_ns)
        report = self.report()
        report["workers"] = {}
        self.fails(report=report)
        report = dict(devices=[0, 1, 2, 4],
                      workers={str(d): {"pid": 5000 + d} for d in (0, 1, 2, 4)})
        self.fails(report=report)

    def test_plan_types_ranges_and_links(self):
        with self.assertRaises(ValueError):
            fleet_identity.verify_identity(self.report(), None, self.frames(),
                                           self.first_ns, self.last_ns,
                                           max_gap_ns=self.max_gap_ns)
        for plan in ((), [], [dict(self.cards[0])],
                     [dict(self.cards[d]) for d in self.devices] * 2):
            self.fails(plan=plan)
        for fault in (None, 3):
            plan = self.plan()
            plan[0] = fault
            self.fails(plan=plan)
        for field in ("device", "uuid", "pci", "pid", "start_ticks"):
            plan = self.plan()
            del plan[0][field]
            self.fails(plan=plan)
        for field, value in (("device", True), ("device", -1), ("device", 2**31),
                             ("pid", True), ("pid", 0), ("pid", -1), ("pid", 2**31),
                             ("start_ticks", True), ("start_ticks", -1),
                             ("start_ticks", 2**63),
                             ("uuid", ""), ("uuid", "GPU-00000000-0000-0000-0000-00000000000"),
                             ("uuid", "gpu-00000000-0000-0000-0000-000000000000"),
                             ("uuid", 3),
                             ("pci", ""), ("pci", "000:01:00.0"), ("pci", "00000:01:00.0"),
                             ("pci", "0000:01:20.0"), ("pci", "0000:01:00.8"),
                             ("pci", "0000:100:00.0"), ("pci", "0000:01:00"),
                             ("pci", 3)):
            plan = self.plan()
            plan[0][field] = value
            self.fails(plan=plan)
        plan = self.plan()
        plan[0]["device"] = 9
        self.fails(plan=plan)
        plan = self.plan()
        plan[0]["pid"] += 1
        self.fails(plan=plan)

    def test_frame_types_stability_and_start_order(self):
        with self.assertRaises(ValueError):
            fleet_identity.verify_identity(self.report(), self.plan(), None,
                                           self.first_ns, self.last_ns,
                                           max_gap_ns=self.max_gap_ns)
        for frames in ((), [], [dict(time_ns=1, cards=[])]):
            self.fails(frames=frames)
        frames = self.frames()
        frames[0] = 3
        self.fails(frames=frames)
        for stamp in (True, -1, 2**63):
            frames = self.frames()
            frames[0]["time_ns"] = stamp
            self.fails(frames=frames)
        for cards in (None, (), [], [dict(self.cards[d]) for d in self.devices[:3]],
                      [dict(self.cards[d]) for d in self.devices] + [dict(self.cards[0])]):
            frames = self.frames()
            frames[0]["cards"] = cards
            self.fails(frames=frames)
        for card_fault in (None, 3):
            frames = self.frames()
            frames[0]["cards"][0] = card_fault
            self.fails(frames=frames)
        for field in ("device", "uuid", "pci", "pid", "start_ticks"):
            frames = self.frames()
            del frames[0]["cards"][0][field]
            self.fails(frames=frames)
        for field, value in (("device", True), ("device", -1), ("device", 2**31),
                             ("pid", True), ("pid", 0), ("pid", 2**31),
                             ("start_ticks", True), ("start_ticks", -1),
                             ("start_ticks", 2**63),
                             ("uuid", ""), ("pci", "0000:01:20.0")):
            frames = self.frames()
            frames[0]["cards"][0][field] = value
            self.fails(frames=frames)
        for field in ("uuid", "pci", "pid", "start_ticks"):
            frames = self.frames()
            card = frames[0]["cards"][0]
            other = next(c for c in frames[0]["cards"] if c["device"] != card["device"])
            card[field] = other[field]
            self.fails(frames=frames)
        frames = self.frames()
        frames[0]["cards"][0]["device"] = 9
        self.fails(frames=frames)
        frames = self.frames()
        frames[0]["cards"][0]["device"] = frames[0]["cards"][1]["device"]
        self.fails(frames=frames)
        frames = self.frames()
        frames[1]["time_ns"] = frames[0]["time_ns"]
        self.fails(frames=frames)
        frames = self.frames()
        frames[1]["time_ns"] = frames[0]["time_ns"] - 1
        self.fails(frames=frames)
        frames = self.frames()
        for frame in frames:
            for card in frame["cards"]:
                if card["device"] == 3:
                    card["start_ticks"] = 0
        self.fails(frames=frames)

    def clock_frames(self, hz=100, offset=12_000_000_000):
        return [dict(f, boot_id="test-boot", clock_ticks_per_second=hz,
                     boottime_ns=offset + f["time_ns"]) for f in self.frames()]

    def test_process_start_uses_capture_ticks_and_boot_time(self):
        # 1300 ticks at 100 Hz is 13 seconds. The first observation on
        # the request clock is at 1 second, independently of boot time.
        self.fails(frames=self.clock_frames(offset=0))
        self.fails(frames=self.clock_frames(offset=11_999_999_999))
        self.assertEqual(self.verify(frames=self.clock_frames()), self.verify())
        self.assertEqual(self.verify(frames=self.clock_frames(hz=1300, offset=0)),
                         self.verify())
        # Without a conversion, raw process ticks only identify a generation.
        self.times = list(range(10, 111, 10))
        self.assertEqual(len(self.verify(first_ns=20, last_ns=100, gap=10)), 4)

    def test_boot_time_boundary_is_exact_above_float_precision(self):
        hz = 250
        start = 2**35 + 1
        self.cards[3]["start_ticks"] = start
        offset = start * 1_000_000_000 // hz - self.times[0]
        self.verify(frames=self.clock_frames(hz, offset))
        self.fails(frames=self.clock_frames(hz, offset - 1))

    def test_incomplete_or_inconsistent_boot_clock(self):
        for field in ("boot_id", "clock_ticks_per_second", "boottime_ns"):
            for idx in (0, 4, -1):
                frames = self.clock_frames()
                del frames[idx][field]
                self.fails(frames=frames)
        for field, errors in (("boot_id", ("", "other", None, True)),
                              ("clock_ticks_per_second", (True, 0, -1, 100.0, 101)),
                              ("boottime_ns", (True, -1, 2**63, 13_000_000_000))):
            for value in errors:
                frames = self.clock_frames()
                frames[4][field] = value
                self.fails(frames=frames)
        for idx in (0, 4, -1):
            frames = self.frames()
            frames[idx] = self.clock_frames()[idx]
            self.fails(frames=frames)

    def test_window_coverage_gaps_and_limits(self):
        for first, last, gap in ((True, self.last_ns, self.max_gap_ns),
                                 (-1, self.last_ns, self.max_gap_ns),
                                 (self.first_ns, True, self.max_gap_ns),
                                 (self.first_ns, 2**63, self.max_gap_ns),
                                 (self.first_ns, self.first_ns, self.max_gap_ns),
                                 (self.first_ns, self.last_ns, True),
                                 (self.first_ns, self.last_ns, 0),
                                 (self.first_ns, self.last_ns, -1),
                                 (self.first_ns, self.last_ns, 2**63)):
            self.fails(first_ns=first, last_ns=last, gap=gap)
        self.fails(first_ns=900_000_000)
        self.fails(last_ns=2_100_000_000)
        self.fails(first_ns=1_110_000_000, last_ns=1_190_000_000)
        self.fails(gap=50_000_000)
        self.verify(gap=100_000_000)

    def test_only_gaps_intersecting_the_window_are_bounded(self):
        self.times = [0, 100, 110, 120, 130, 300]
        self.verify(first_ns=100, last_ns=130, gap=10)
        self.fails(first_ns=99, last_ns=130, gap=10)
        self.fails(first_ns=100, last_ns=131, gap=10)
        # Identity is still checked outside the window, even at a touch.
        frames = self.frames()
        frames[-1]["cards"][2]["start_ticks"] += 1
        self.fails(frames=frames, first_ns=100, last_ns=130, gap=10)

    def test_inputs_are_not_modified(self):
        report = copy.deepcopy(self.report())
        plan = copy.deepcopy(self.plan())
        frames = copy.deepcopy(self.frames())
        self.assertEqual(self.verify(report=report, plan=plan, frames=frames),
                         {d: self.cards[d]["uuid"] for d in self.devices})
        self.assertEqual(report, self.report())
        self.assertEqual(plan, self.plan())
        self.assertEqual(frames, self.frames())


if __name__ == "__main__":
    unittest.main()
