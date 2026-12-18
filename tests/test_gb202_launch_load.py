"""Synthetic load observations. No services, GPU or request contents."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from experiments.gb202.launch_load import held_load_ok, idle_counters_ok


class LoadChecks(unittest.TestCase):
    def setUp(self):
        self.held = (4, 1)
        self.row = {
            "miner_generation": 4,
            "runtime_generation": 1,
            "queued": [],
            "active": [],
            "unknown": [],
            "power_commissioned": True,
            "gpu_unknown": False,
            "miner_resume_hold": False,
            "stop_failed": False,
            "engine_state": "ready",
            "mining_enabled": True,
            "model_hold": False,
            "benchmark_hold": True,
            "miner_running": False,
            "srb_state": "stopped",
        }

    def test_idle_only_while_held(self):
        self.assertTrue(held_load_ok(self.row, 0, self.held))
        for key in self.row:
            with self.subTest(missing=key):
                row = self.row.copy()
                del row[key]
                self.assertFalse(held_load_ok(row, 0, self.held))
        for key, value in (("engine_state", "stopped"), ("srb_state", "running")):
            self.assertFalse(held_load_ok(dict(self.row, **{key: value}), 0, self.held))

    def test_raw_queues_not_false_or_empty_lookalikes(self):
        for key in ("queued", "active", "unknown"):
            for bad in (["sample"], "", {}, (), False, 0, 0.0, None):
                with self.subTest(key=key, bad=bad):
                    self.assertFalse(held_load_ok(dict(self.row, **{key: bad}), 0, self.held))

    def test_flags_are_booleans(self):
        for key, value in self.row.items():
            if type(value) is bool:
                for bad in (not value, int(value), float(value), None):
                    with self.subTest(key=key, bad=bad):
                        self.assertFalse(held_load_ok(dict(self.row, **{key: bad}), 0, self.held))

    def test_held_pair_cannot_change_or_alias_booleans(self):
        for key, value in (("miner_generation", 4), ("runtime_generation", 1)):
            for bad in (float(value), True, value + 1):
                self.assertFalse(held_load_ok(dict(self.row, **{key: bad}), 0, self.held))
        for bad in ((4, True), (4.0, 1), [4, 1], (4,), None):
            self.assertFalse(held_load_ok(self.row, 0, bad))

    def test_integer_zero_for_each_count(self):
        self.assertTrue(idle_counters_ok(0, 0))
        for bad in (1, -1, False, 0.0, "", [], {}, None):
            with self.subTest(bad=bad):
                self.assertFalse(held_load_ok(self.row, bad, self.held))
                self.assertFalse(idle_counters_ok(bad, 0))
                self.assertFalse(idle_counters_ok(0, bad))


if __name__ == "__main__":
    unittest.main()
