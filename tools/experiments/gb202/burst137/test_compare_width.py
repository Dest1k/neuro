# SPDX-License-Identifier: MIT
"""Fabricated intervals test the arithmetic only. No site or accelerator access."""
from hashlib import sha256
import json
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch

mod = runpy.run_path(str(Path(__file__).with_name("compare_width.py")))


def pair(reverse=False, width=2):
    def arm(width, elapsed, scan):
        return dict(width=width, timed_ns=elapsed, scan_wall_ns=scan,
                    outside_scan_ns=elapsed - scan,
                    local_th_s=mod["trace"]["HASHES"] / (elapsed*1000))

    one = arm(1, 150 if reverse else 120, 100)
    candidate = arm(width, 125 if reverse else 100, 105 if reverse else 90)
    return dict(operation=f"op{int(reverse)}", generation=f"generation{int(reverse)}",
                report=dict(backend="sm120", first=candidate if reverse else one,
                            second=one if reverse else candidate))


class Compare(unittest.TestCase):
    def test_same_work(self):
        r = mod["compare"](pair(), pair(True))
        self.assertTrue(r["same_direction"])
        self.assertFalse(r["pool_credit_measured"])
        self.assertEqual(r["mean_saved_ns"], 22.5)
        self.assertEqual([x["local_gain_pct"] for x in r["rows"]], [20, 20])
        self.assertEqual(r["rows"][1]["saved_ns"],
                         dict(timed_ns=25, scan_wall_ns=-5, outside_scan_ns=30))

    def test_order_effect(self):
        reverse = pair(True)
        arm = reverse["report"]["first"]
        arm.update(timed_ns=160, outside_scan_ns=55,
                   local_th_s=mod["trace"]["HASHES"] / 160000)
        r = mod["compare"](pair(), reverse)
        self.assertFalse(r["same_direction"])
        self.assertLess(r["rows"][1]["local_gain_pct"], 0)

    def test_reciprocal_widths(self):
        for width in (2, 4, 8, 16):
            with self.subTest(width=width):
                result = mod["compare"](pair(width=width), pair(True, width))
                self.assertEqual([x["order"] for x in result["rows"]], [[1, width], [width, 1]])
                for row in result["rows"]:
                    self.assertEqual({k for k in row if k.startswith("width")}, {"width1", f"width{width}"})
                    self.assertEqual(row[f"width{width}"]["width"], width)
                    self.assertEqual(row["local_gain_pct"], 20)

    def test_mixed_or_unsupported(self):
        for width in (2, 4, 8, 16):
            for other in (2, 4, 8, 16, 32, float(width)):
                if type(other) is int and width == other:
                    continue
                with self.subTest(width=width, other=other), self.assertRaises(ValueError):
                    mod["compare"](pair(width=width), pair(True, other))
        for width in (0, 1, 3, 32, 8.0, 16.0, True):
            with self.subTest(width=width), self.assertRaises(ValueError):
                mod["compare"](pair(width=width), pair(True, width))

    def test_refusals(self):
        for k in ("generation", "operation"):
            with self.assertRaises(ValueError):
                mod["compare"](pair(), dict(pair(True), **{k: pair()[k]}))
        for key in ("timed_ns", "scan_wall_ns", "outside_scan_ns", "local_th_s", "width"):
            bad = pair(True)
            bad["report"]["first"][key] += 1
            with self.assertRaises(ValueError):
                mod["compare"](pair(), bad)
        bad = pair(True)
        bad["report"]["backend"] = "host-model"
        with self.assertRaises(ValueError):
            mod["compare"](pair(), bad)
        with self.assertRaises(ValueError):
            mod["compare"](pair(True), pair())

    def test_copy_and_evidence_binding(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            def write(key, **data):
                target = folder / (key + ".json")
                target.parent.mkdir(exist_ok=True)
                target.write_bytes(json.dumps(data).encode())
                return sha256(target.read_bytes()).hexdigest()

            case = pair()
            bind = dict(operation=case["operation"], generation=case["generation"],
                        version="build", widths=[1, 2])
            ident = dict(operation=bind["operation"])
            seal = write("binding", **bind, ranks=[0], leg="X", probe="offline-burst137")
            write("delivery", receipt=dict(**ident, generation=bind["generation"],
                                            pin=mod["MANIFEST"], binding=seal))
            write("worker-closed", **ident, proof=write("worker-retire/returned", ok=True),
                  worker_restored=True, remaining=0)
            report = case["report"]
            out = sha256(b"test").hexdigest()
            probe = write("preserved/probe", result=dict(
                status="ok", rc=0, launched=True, released=True, group_empty=True,
                observed=2, pid=3, ppid=2, hardware=dict(pid=3, released=True, absent=True),
                widths=[1, 2], raw="test", out=out, err=sha256(b"").hexdigest(),
                start_ns=1, end_ns=2, ctx="", report=report,
                journals=dict(template="01", first="02", second="02")))
            proof = write("success-evidence", **bind, success=True, return_ok=True,
                          comparison_eligible=True, model_requests=0,
                          accounting=dict(control_delivered=0), probe_sha256=probe,
                          probe_status="ok", probe_rc=0, report=report, frames={"key": out})
            write("closed", **ident, proof=proof, service_verified=True, slot_released=True,
                  spent=True, comparison_eligible=True, hardware_trial=True, version="build")
            with patch.dict(mod["trace"], check=lambda *a, **k: report), \
                 patch.dict(mod["journal"], verify=lambda *a: dict(sha256={"key": out})):
                self.assertEqual(mod["measured"](folder, [1, 2], None), case)
                with self.assertRaises(ValueError):
                    mod["measured"](folder, [2, 1], None)
                write("preserved/probe", result={})
                with self.assertRaises(ValueError):
                    mod["measured"](folder, [1, 2], None)


if __name__ == "__main__":
    unittest.main()
