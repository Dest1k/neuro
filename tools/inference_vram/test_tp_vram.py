"""Offline unit tests. No worker process, CUDA, NVML or framework import."""
from dataclasses import replace
import json
from types import SimpleNamespace
import unittest
from uuid import UUID

from tp_vram import Binding, Probe, aggregate, plateau


class FakeCuda:
    def __init__(self, physical):
        self.uuid = physical
        self.device = 0
        self.initialized = True
        self.backend = "native"
        self.loads = 0
        self.resets = 0
        self.stats = {}
        for k, current, peak in (("allocated", 350, 500), ("reserved", 600, 700),
                                 ("inactive_split", 100, 150)):
            self.set(k, current, peak)

    def set(self, field, now, peak):
        self.stats[field + "_bytes.all.current"] = now
        self.stats[field + "_bytes.all.peak"] = peak

    def is_initialized(self):
        return self.initialized

    def current_device(self):
        return self.device

    def get_device_properties(self, device):
        return SimpleNamespace(uuid=self.uuid)

    def get_allocator_backend(self):
        return self.backend

    def memory_stats(self, device):
        self.loads += 1
        return self.stats.copy()

    def reset_peak_memory_stats(self, device):
        self.resets += 1
        for key in list(self.stats):
            if key.endswith(".peak"):
                self.stats[key] = self.stats[key[:-4] + "current"]


class Rig:
    def __init__(self, rank=0):
        full = UUID(int=rank + 11)
        # Separate containers may legitimately share the same local PID and device ordinal.
        self.plan = Binding(rank, 0, "GPU-" + str(full), 41, 20400 + rank, 5678 + rank, "domain-x")
        self.cuda = FakeCuda(full.bytes)
        self.now = 100 + rank
        self.rank = rank
        self.local_pid = self.plan.local_pid
        self.own = dict(host_pid=self.plan.host_pid, local_pid=self.local_pid,
                        start_ticks=self.plan.start_ticks, used_bytes=700)
        self.board = dict(full_gpu=True, complete=True, uuid=full.hex, clock_domain="domain-x",
                          total_bytes=1100, used_bytes=900, free_bytes=150,
                          processes=[self.own, dict(host_pid=9999, used_bytes=120)])
        self.probe = Probe(self.plan, self.cuda, self.read, lambda: self.rank, max_span_ns=10,
                           clock=self.tick, getpid=lambda: self.local_pid)

    def tick(self):
        self.now += 1
        return self.now

    def read(self, expected):
        return {"sample_ns": self.tick(), **self.board}

    def public(self):
        return self.probe.sample("idle").public()

    def begin(self, number):
        return self.probe.begin_wave(number, isolated=True, drained=True)


class ProbeTests(unittest.TestCase):
    def assertUnknown(self, result):
        self.assertIs(result["ok"], False)
        self.assertIsNone(result["bytes"])

    def test_accounting_no_reset_no_identifiers(self):
        r = Rig()
        result = r.public()
        self.assertTrue(result["ok"])
        self.assertEqual(r.cuda.resets, 0)
        self.assertEqual(r.cuda.loads, 2)
        b = result["bytes"]
        self.assertEqual((b["allocated"], b["allocated_peak"]), (350, 500))
        self.assertEqual((b["reserved"], b["reserved_peak"]), (600, 700))
        self.assertEqual((b["inactive_split"], b["inactive_split_peak"]), (100, 150))
        self.assertEqual(b["reserved_not_allocated"], 250)
        self.assertEqual(b["pid_outside_reserved"], 100)
        self.assertEqual(b["gpu_outside_reserved"], 300)
        self.assertEqual(b["other_gpu_used"], 200)
        self.assertEqual(b["other_processes"], 120)
        self.assertEqual(b["process_sum"], 820)
        self.assertEqual(b["used_unattributed"], 80)
        self.assertEqual(b["outside_used_and_free"], 50)
        self.assertEqual(b["free"] + b["outside_used_and_free"] + b["gpu_used"], b["total"])
        for secret in (r.plan.gpu_uuid, str(r.plan.host_pid), r.plan.clock_domain):
            self.assertNotIn(secret, json.dumps(result))

    def test_identity_failures(self):
        for attr, value in (("rank", 1), ("local_pid", 20)):
            r = Rig()
            setattr(r, attr, value)
            self.assertUnknown(r.public())
        for key, value in (("local_pid", 42), ("host_pid", 42), ("start_ticks", 999)):
            r = Rig()
            r.own[key] = value
            self.assertUnknown(r.public())
        for attr, value in (("uuid", UUID(int=88)), ("device", 1),
                            ("initialized", False), ("backend", "cudaMallocAsync")):
            r = Rig()
            setattr(r.cuda, attr, value)
            self.assertUnknown(r.public())
            self.assertEqual(r.cuda.loads, 0)

    def test_board_identity_age_and_completeness(self):
        for key, value in (("sample_ns", 90), ("sample_ns", 130), ("full_gpu", False),
                           ("complete", 1), ("clock_domain", "unrelated"),
                           ("uuid", "MIG-" + str(UUID(int=11))), ("uuid", str(UUID(int=4))),
                           ("total_bytes", 1000), ("free_bytes", None), ("used_bytes", 750),
                           ("used_bytes", -1), ("processes", [])):
            with self.subTest(field=key):
                r = Rig()
                r.board[key] = value
                self.assertUnknown(r.public())
        r = Rig()
        r.board["processes"].append(r.own.copy())
        self.assertUnknown(r.public())
        r = Rig()
        r.probe.max_span_ns = 2
        self.assertUnknown(r.public())

    def test_unsupported_numbers_and_missing_fields(self):
        for value in (599, -1, True, 2**64 - 1, None, float("nan")):
            r = Rig()
            r.own["used_bytes"] = value
            self.assertUnknown(r.public())
        for key in FakeCuda(UUID(int=21)).stats:
            r = Rig()
            del r.cuda.stats[key]
            self.assertUnknown(r.public())
        for k, v, peak in (("reserved", 400, 700), ("reserved", 600, 410),
                            ("inactive_split", 100, 20), ("allocated", 1, 2000)):
            r = Rig()
            r.cuda.set(k, v, peak)
            self.assertUnknown(r.public())

    def test_change_during_board_read(self):
        r = Rig()

        def move(key):
            r.cuda.set("allocated", 300, 500)
            return r.read(key)

        r.probe.read_board = move
        self.assertEqual(r.public()["error"], "allocator_changed")

    def test_exceptions_are_private(self):
        def fail(*args):
            raise RuntimeError("private-device-detail")

        r = Rig()
        r.probe.read_board = fail
        result = r.public()
        self.assertUnknown(result)
        self.assertNotIn("private", json.dumps(result))
        self.assertEqual(result["error"], "source_unavailable")

    def test_reset_requires_explicit_boundary_and_order(self):
        r = Rig()
        for flags in ({}, {"isolated": True}, {"drained": True}, {"isolated": 1, "drained": True}):
            self.assertUnknown(r.probe.begin_wave(1, **flags).public())
        self.assertEqual(r.cuda.resets, 0)
        point = r.begin(1).public()
        self.assertEqual((point["phase"], point["wave"]), ("baseline", 1))
        self.assertEqual(point["bytes"]["reserved_peak"], 600)
        self.assertUnknown(r.begin(1).public())
        self.assertEqual(r.cuda.resets, 1)
        self.assertTrue(r.begin(2).public()["ok"])

    def test_failed_reset_invalidates_wave(self):
        r = Rig()
        reset = r.cuda.reset_peak_memory_stats
        r.cuda.reset_peak_memory_stats = lambda _: None
        self.assertEqual(r.begin(1).public()["error"], "reset_unconfirmed")
        self.assertUnknown(r.public())
        self.assertUnknown(r.probe.mark_wave(2).public())
        r.cuda.reset_peak_memory_stats = reset
        self.assertUnknown(r.begin(1).public())
        self.assertTrue(r.begin(2).public()["ok"])


class FleetTests(unittest.TestCase):
    def setUp(self):
        self.rigs = [Rig(i) for i in range(4)]
        self.plan = [r.plan for r in self.rigs]

    def batch(self, number):
        for r in self.rigs:
            self.assertTrue(r.begin(number).public()["ok"])
        return [r.probe.sample("idle") for r in self.rigs]

    def summary(self, points, **kw):
        opts = dict(wave=1, phase="idle", begin_ns=100, end_ns=150, max_span_ns=10)
        return aggregate(self.plan, points, **dict(opts, **kw))

    def test_sum_and_minimum(self):
        self.rigs[1].board["free_bytes"] = 145
        result = self.summary(self.batch(1)[::-1])
        self.assertTrue(result["ok"])
        self.assertEqual(result["bytes"]["pid_outside_reserved"], 400)
        self.assertEqual(result["bytes"]["gpu_used"], 3600)
        self.assertEqual(result["min_free_bytes"], 145)
        self.assertNotIn("reserved_peak", result["bytes"])
        self.assertEqual(result["sum_of_worker_peaks_bytes"]["allocated_peak"], 1400)
        self.assertNotIn("domain-x", json.dumps(result))

    def test_mixed_missing_and_duplicate(self):
        batch = self.batch(1)
        for points in (batch[:-1], [batch[0], *batch[:-1]], [Rig().probe.sample("idle"), *batch[1:]]):
            self.assertFalse(self.summary(points)["ok"])
        for options in (dict(phase="decode"), dict(wave=2), dict(end_ns=110),
                        dict(begin_ns=149), dict(max_span_ns=6)):
            self.assertFalse(self.summary(batch, **options)["ok"])
        orig = self.plan[0]
        for field in ("host_pid", "rank", "gpu_uuid", "clock_domain"):
            val = getattr(self.plan[1], field) if field != "clock_domain" else "other"
            self.plan[0] = replace(orig, **{field: val})
            self.assertFalse(self.summary(batch)["ok"])

    def test_incomplete_first_rank_and_inconsistent_totals(self):
        batches = [self.batch(wave) for wave in (1, 2, 3)]
        point = batches[0][0]
        good = point._values
        bad = [good[:i] + good[i+1:] for i in range(len(good))]
        bad.extend([good + (good[0],), good + (("extra", 0),),
                    tuple(dict(good, free=True).items()),
                    tuple(dict(good, pid_outside_reserved=999).items()),
                    tuple(dict(good, reserved_peak=599).items())])
        for values in bad:
            invalid = replace(point, _values=values)
            batches[0][0] = invalid
            self.assertFalse(invalid.public()["ok"])
            self.assertFalse(self.summary(batches[0])["ok"])
            self.assertFalse(plateau(self.plan, batches, matched_idle=True,
                                     tolerance_bytes=5, max_span_ns=10)["ok"])

    def test_plateau_is_per_rank(self):
        opts = dict(matched_idle=True, tolerance_bytes=5, max_span_ns=10)
        batches = [self.batch(i) for i in (1, 2, 3)]
        self.assertTrue(plateau(self.plan, batches, **opts)["within_tolerance"])
        for bad in (batches[:2], batches[::-1], [batches[0]] * 3):
            self.assertFalse(plateau(self.plan, bad, **opts)["ok"])
        # Offsetting changes leave fleet totals flat, but per-rank ranges change.
        for r, value in zip(self.rigs, (610, 590)):
            r.cuda.set("reserved", value, value)
        batches.append(self.batch(4))
        result = plateau(self.plan, batches, **opts)
        self.assertFalse(result["within_tolerance"])
        self.assertEqual(result["workers"][0]["range_bytes"]["reserved"], 10)
        self.assertTrue(result["workers"][2]["within_tolerance"])
        opts["matched_idle"] = False
        self.assertFalse(plateau(self.plan, batches, **opts)["ok"])

    def test_passive_waves_and_mixed_peak_history(self):
        batches = []
        for wave in (1, 2, 3):
            for r in self.rigs:
                self.assertIsNone(r.probe.mark_wave(wave).public()["reset_wave"])
            batches.append([r.probe.sample("idle") for r in self.rigs])
        report = plateau(self.plan, batches, matched_idle=True, tolerance_bytes=0, max_span_ns=10)
        self.assertTrue(report["within_tolerance"])
        self.assertEqual(sum(r.cuda.resets for r in self.rigs), 0)
        self.assertIsNone(self.summary(batches[0])["reset_wave"])
        self.assertEqual(self.rigs[0].begin(4).public()["reset_wave"], 4)
        for r in self.rigs[1:]:
            r.probe.mark_wave(4)
        mixed = [r.probe.sample("idle") for r in self.rigs]
        self.assertFalse(self.summary(mixed, wave=4, end_ns=300)["ok"])


if __name__ == "__main__":
    unittest.main()
