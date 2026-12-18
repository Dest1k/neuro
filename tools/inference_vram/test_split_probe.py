"""In-memory checks for both bracketing orders. No real process or driver access."""
from dataclasses import replace
import json
import unittest

from nvml_board import Identity
from split_probe import Tag, host_point, join, torch_public, worker_point
from test_nvml_board import NVML, Proc, _BOOT
from test_tp_vram import Rig


class Tests(unittest.TestCase):
    def setUp(self):
        self.r = Rig()
        self.tag = Tag(self.r.plan, Identity(_BOOT, 55, 66, 88), 3, "idle")
        self.local = Proc(41, 66, b"41")
        self.host = Proc(20400, 55, b"20400 123 41")
        for field in ("stat", "status"):
            self.host.info["20400/" + field] = self.host.info.pop("self/" + field)
        self.host.nodes.update({"self/ns/pid": 55, "20400/ns/pid": 66, "20400/ns/time": 88})
        self.nvml = NVML(self.r.plan.gpu_uuid)

    def w(self):
        return worker_point(self.tag, self.r.cuda, self.local, lambda: self.r.rank,
                            max_span_ns=3, clock=self.r.tick, getpid=lambda: self.r.local_pid)

    def h(self):
        return host_point(self.tag, self.nvml, self.host, max_span_ns=3, clock=self.r.tick)

    def merge(self, *samples):
        return join(*samples, max_span_ns=8).public()

    def test_both_orders(self):
        a = self.merge(self.w(), self.h(), self.w())
        b = self.merge(self.h(), self.w(), self.h())
        self.assertTrue(a["ok"] and b["ok"])
        self.assertEqual(a["bytes"], b["bytes"])
        self.assertEqual(a["bytes"]["pid_used"], 700)
        self.assertEqual(a["bytes"]["pid_outside_reserved"], 100)
        self.assertEqual(a["bytes"]["gpu_outside_reserved"], 300)
        self.assertIsNone(a["reset_wave"])
        self.assertNotIn("20400", json.dumps(a))
        self.assertEqual(self.r.cuda.resets, 0)

    def test_host_missing_does_not_discard_torch(self):
        def fail(*args):
            raise RuntimeError("private-error")
        self.nvml.nvmlDeviceGetMigMode = fail
        a, b, c = self.w(), self.h(), self.w()
        self.assertIsNone(b)
        s = torch_public(a)
        self.assertTrue(s["ok"])
        self.assertEqual(len(s["bytes"]), 6)
        self.assertEqual(s["bytes"]["allocated"], 350)
        self.assertNotIn("pid_used", s["bytes"])
        self.assertFalse(self.merge(a, b, c)["ok"])
        self.assertFalse(torch_public(None)["ok"])

    def test_crossed_identity(self):
        for key, value in (("20400/ns/pid", 55), ("20400/ns/time", 90), ("1/ns/pid", 66)):
            old = self.host.nodes[key]
            self.host.nodes[key] = value
            self.assertIsNone(self.h())
            self.host.nodes[key] = old
        self.host.info["20400/status"] = b"NSpid: 20400 42"
        self.assertIsNone(self.h())
        self.assertIsNotNone(self.w())

    def test_recycled_pid_and_wrong_worker(self):
        k = "20400/stat"
        self.host.info[k] = self.host.info[k].replace(b"5678", b"8888")
        self.assertIsNone(self.h())
        self.r.rank = 1
        self.assertIsNone(self.w())
        self.r.rank = 0
        self.r.local_pid = 20400
        self.assertIsNone(self.w())

    def test_inconsistent_phase_window_and_binding(self):
        a, b, c = self.w(), self.h(), self.w()
        self.assertFalse(self.merge(c, b, a)["ok"])
        self.assertFalse(self.merge(a, a, c)["ok"])
        self.assertFalse(self.merge(a, replace(b, begin=a.end), c)["ok"])
        self.assertFalse(join(a, b, c, max_span_ns=4).public()["ok"])
        for tag in (replace(self.tag, wave=4), replace(self.tag, phase="decode"),
                    replace(self.tag, binding=replace(self.r.plan, host_pid=41)),
                    replace(self.tag, identity=replace(self.tag.identity, time_ns=7))):
            self.assertFalse(self.merge(a, replace(b, tag=tag), c)["ok"])

    def test_moving_endpoints(self):
        a, b = self.w(), self.h()
        self.r.cuda.set("allocated", 351, 500)
        self.assertFalse(self.merge(a, b, self.w())["ok"])
        a, b = self.h(), self.w()
        self.nvml.rows[0] = (20400, 699)
        self.assertFalse(self.merge(a, b, self.h())["ok"])

    def test_incomplete_or_corrupt_saved_counters(self):
        a, b, c = self.w(), self.h(), self.w()
        good = a.values
        bad = [good[:i] + good[i+1:] for i in range(len(good))]
        bad.extend([good + (good[0],), good + (("extra", 1),),
                    tuple(dict(good, reserved=True).items()),
                    tuple(dict(good, inactive_split=300, inactive_split_peak=300).items()),
                    tuple(dict(good, allocated_peak=0).items())])
        for values in bad:
            left = replace(a, values=values)
            self.assertFalse(torch_public(left)["ok"])
            self.assertFalse(self.merge(left, b, replace(c, values=values))["ok"])
        self.assertFalse(torch_public(replace(a, end=a.begin-1))["ok"])

    def test_inconsistent_saved_host_identity(self):
        a, b, c = self.w(), self.h(), self.w()
        for identity in ((0, (20400, 41)), (2, (20400, 42)), (2, (20400, 0, 41))):
            self.assertFalse(self.merge(a, replace(b, values=(identity, *b.values[1:])), c)["ok"])

    def test_negative_residual(self):
        self.nvml.rows[0] = (20400, 599)
        self.assertFalse(self.merge(self.w(), self.h(), self.w())["ok"])


if __name__ == "__main__":
    unittest.main()
